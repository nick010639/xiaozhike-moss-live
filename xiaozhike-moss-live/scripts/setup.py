"""Prepare a verified project and hand interactive setup to a local Windows console."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import venv

SKILL = Path(__file__).resolve().parents[1]
SOURCE = SKILL / "assets" / "project"


def files(target):
    manifest = json.loads((SKILL / "assets" / "manifest.json").read_text(encoding="utf-8"))
    for rel, digest in manifest.items():
        path = (SOURCE / rel).resolve()
        if not path.is_relative_to(SOURCE) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("分享包校验失败，请重新获取完整包。")
        if target != "c3" and rel == "一键安装（清空原固件）.bat":
            continue
        dest = {"ignore.txt": ".gitignore", "firmware/sdkconfig.cfg": "firmware/sdkconfig.defaults"}.get(rel, rel)
        yield dest, path


def create(path, target):
    checked = list(files(target))
    if path.exists() or path.is_relative_to(SKILL) or path.is_symlink():
        raise ValueError("请指定尚不存在的独立工程目录，不覆盖旧项目或 Skill。")
    path.mkdir(parents=True)
    for rel, src in checked:
        dest = path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    (path / "target.txt").write_text(target + "\n", encoding="ascii")
    print(f"已生成工程（{target}），未接触设备：{path}", flush=True)


def run(path, cmd, label):
    print(label, flush=True)
    done = subprocess.run(cmd, cwd=path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if done.returncode:
        # Do not echo installer proxy credentials, file contents, or simulated chat messages.
        reason = "未完成"
        for token, message in [(b"ProxyError", "代理不可达"), (b"SSLError", "证书验证失败"),
                               (b"timed out", "连接超时"), (b"No matching distribution", "缺少适配包"),
                               (b"ModuleNotFoundError", "缺少运行库"), (b"DLL load failed", "动态库加载失败")]:
            if token in done.stdout:
                reason = message
                break
        print(f"{label}（{reason}，退出码 {done.returncode}）", flush=True)
        return False
    return True


def prepare(path, target, model):
    env = path / ".venv"
    exe = env / "Scripts" / "python.exe"
    if not exe.exists():
        venv.EnvBuilder(with_pip=True).create(env)
    cmd = [str(exe), "-B", "-X", "utf8"]
    if not run(path, [*cmd, "-m", "pip", "install", "--disable-pip-version-check",
                      "--no-input", "-r", "requirements.txt"], "在项目虚拟环境安装依赖…"):
        raise ValueError("请核查 Python 版本、网络和 pip 源。可用 --resume 续跑。")
    code = "import start, board, character, sherpa_onnx, esptool, pypinyin; character.load()"
    if target == "c3" and (path / "images/c3/build.json").is_file():
        code += "; board.checked_images()"
    if not run(path, [*cmd, "-c", code], "检查程序和所选资源…"):
        raise ValueError("请检查依赖、角色设置和资源完整性。")
    if not run(path, [*cmd, "-m", "unittest", "discover", "-s", "tests"], "正在运行本地模拟测试…"):
        raise ValueError("模拟测试未通过。请在工程中重跑 unittest 查看失败项，暂不连接设备。")
    print("本地模拟通过，未联网对话、未操作任何串口。", flush=True)
    if model != "skip":
        src = [] if model == "download" else [str(Path(model).resolve())]
        if not run(path, [*cmd, "models.py", *src], "准备中文唤醒模型…"):
            print("语音唤醒尚未就绪。菜单 4 仍可直接聊天，或稍后单独重跑 models.py。", flush=True)
            return 2
        print("唤醒模型已验证并加载。", flush=True)
    return 0


def compile_and_check(path, backend):
    if backend == "wsl":
        cmd = ["wsl.exe", "--exec", "bash", "-lc",
               "set -e; source ~/esp/esp-idf/export.sh >/dev/null; python3 -B build_c3.py"]
    else:
        env = os.environ.get("IDF_PYTHON_ENV_PATH")
        python = str(Path(env) / "Scripts/python.exe") if env else sys.executable
        cmd = [python, "-B", "-X", "utf8", "build_c3.py"]
    if not run(path, cmd, "编译并核对同款 C3 语音跟手固件…"):
        raise ValueError("未完成固件编译。请在 ESP-IDF 6.0.2 环境中执行 build_c3.py，之后再跑模拟测试。")
    py = [str(path / ".venv/Scripts/python.exe"), "-B", "-X", "utf8"]
    if not run(path, [*py, "-c", "import board; board.checked_images()"], "在 Windows 复核固件来源…"):
        raise ValueError("固件与工程不匹配，不能安装。")
    if not run(path, [*py, "-m", "unittest", "discover", "-s", "tests", "-v"], "验证整片擦写和配网模拟…"):
        raise ValueError("刷写模拟未通过，不能安装。")
    print("固件与模拟测试通过，尚未擦写机器人。", flush=True)


def open_installer(path):
    # Leave user input and the long-running voice relay in a separate local console.
    cmd = [str(path / ".venv/Scripts/python.exe"), "-B", "-X", "utf8", "window.py", "install"]
    if subprocess.run(cmd, cwd=path, stdin=subprocess.DEVNULL).returncode:
        raise ValueError("安装窗口未就绪。请检查本机交互桌面，再从该工程运行 window.py install，无需重新编译。")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", choices=["c3", "s3", "unknown"], default="c3")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--prepare", action="store_true", help="安装依赖并执行模拟测试")
    ap.add_argument("--build", choices=["idf", "wsl"], help="仅编译、验证 C3，不自动启动安装")
    launch = ap.add_mutually_exclusive_group()
    launch.add_argument("--install-robot", action="store_true",
                        help="仅当用户明确要求给机器人安装语音时使用，编译验证后自动弹窗")
    launch.add_argument("--no-launch", action="store_true", help="仅准备或演练，不打开安装窗口")
    ap.add_argument("--resume", action="store_true", help="仅对已核实的本项目重试准备，不覆盖代码")
    ap.add_argument("--model", default="download", help="download、skip 或已下载的官方 tar.bz2")
    ap.add_argument("--name")
    ap.add_argument("--wake-word")
    ap.add_argument("--character")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--voice-name")
    group.add_argument("--voice-id")
    group.add_argument("--default-voice", action="store_true")
    args = ap.parse_args()
    if args.install_robot and not args.build:
        raise ValueError("安装机器人语音需要 --prepare --build。只安装 Skill 不要运行本脚本。")
    if args.build and (not args.prepare or args.board != "c3" or args.model == "skip"):
        raise ValueError("一键安装准备只适用于同款 C3，需使用 --prepare 和唤醒模型。")
    path = args.out.resolve()
    if args.prepare and (sys.platform != "win32" or sys.version_info[:2] != (3, 11)
                         or sys.maxsize < 2**32 or platform.machine().lower() not in ("amd64", "x86_64")):
        raise ValueError("自动部署需要 Windows x64 的 Python 3.11。可先不加 --prepare 导出工程。")
    if args.resume:
        if not args.prepare or path.is_relative_to(SKILL) or (path / "target.txt").read_text().strip() != args.board:
            raise ValueError("续跑需要 --prepare 和匹配的原工程。")
        # Never execute a replaced setup, requirements file or test under the guise of a retry.
        for rel, source in files(args.board):
            if rel != "character.json" and (path / rel).read_bytes() != source.read_bytes():
                raise ValueError("工程内容有改动，先核对，请勿覆盖。")
    else:
        create(path, args.board)
    flags = []
    for field in ("name", "wake_word", "character", "voice_name", "voice_id"):
        value = getattr(args, field)
        if value is not None:
            flags.append("--" + field.replace("_", "-") + "=" + value)
    if args.default_voice:
        flags.append("--default-voice")
    code = prepare(path, args.board, args.model) if args.prepare else 0
    if flags:
        python = str(path / ".venv/Scripts/python.exe") if args.prepare else sys.executable
        if not args.prepare:
            flags.append("--offline-export")
        if subprocess.run([python, "-B", "-X", "utf8", "character.py", *flags], cwd=path).returncode:
            raise ValueError("工程已保留，请在工程中用 character.py 修正角色设置，无需重建。")
    if args.build and code == 0:
        compile_and_check(path, args.build)
        if args.install_robot:
            open_installer(path)
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else f"本机准备失败（{type(exc).__name__}），请检查安装环境和目录。")

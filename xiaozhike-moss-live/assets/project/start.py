"""Windows console wizard. Wi-Fi and cloud keys stay out of the agent's terminal."""
import asyncio
import sys
from types import SimpleNamespace

import board
import character
import gateway
import lan
import models
import pairing
import voice


def configure(install):
    if install:
        board.preflight()
        if not models.valid():
            raise board.Stop("请先让助手运行 models.py 准备中文唤醒模型，尚未擦写。")
    if install:
        print("请关闭外接供电，只用 USB 数据线接一台原接线的 ESP32-C3 SuperMini 4 MB。")
    target = board.wait_for_usb()
    host = lan.choose_host(gateway.PORT)
    print("已自动找到开发板和电脑局域网地址。")
    if install:
        print("安装会整片擦除原固件、配网和校准，不备份，只安装 AI 实时语音和头部跟手。")
        print("填完密码按回车即开始安装，之前可按 Ctrl+C 取消。唤醒后会发送语音给 MOSS，可能计费。")
    wifi = pairing.read_wifi()
    if lan.choose_host(gateway.PORT) != host:
        raise board.Stop("填写期间电脑网络发生变化，请重新开始。")
    try:
        pairing.secret(create=True)
        if install:
            target = board.install(target)
        pairing.provision(target, host, wifi, follow=install)
    except ValueError as exc:
        raise board.Stop(str(exc)) from None
    except OSError:
        raise board.Stop("配网未完成。请检查配对文件、连接线和串口占用。已写入固件的只需在「启动小纸壳」选 1。") from None
    print("下次可让助手启动聊天。若连不上或要改 Wi-Fi，只需重新配网，无需重装。")
    launch("wake", host)


def launch(mode, host):
    try:
        pairing.secret()
    except ValueError:
        raise board.Stop("本工程缺少有效的配对文件。首次使用请选 1 配网；已有工程请核对原配对文件。") from None
    profile = character.load()
    matches = None
    if mode == "wake":
        if not models.valid():
            raise board.Stop("未找到校验通过的唤醒模型。可选 4 直接对话，或请 Codex 运行 models.py。")
        try:
            from wake import WakeRecognizer
            matches = WakeRecognizer(wake_word=profile.wake_word).stream
        except ValueError as exc:
            raise board.Stop(str(exc)) from None
        except Exception:
            raise board.Stop("唤醒引擎加载失败，未开启中转。可选 4 直接对话，或请 Codex 检查 models.py。") from None
    params = SimpleNamespace(bind=host, mode=mode, volume=.4, delay_ms=0,
                             edition=profile, record_dir=pairing.PRIVATE / "recordings")
    key = None
    if mode == "acoustic":
        print("本地播放 18 秒合成测试音并录音，三条 WAV 保存在 .private/recordings，测试时请插话。")
        if input("确认周围人同意录音，输入 Y 开始：").strip().upper() != "Y":
            return
    else:
        print("请按原机说明恢复工作供电，避免 USB 和外接电源冲突。保持电脑运行，Ctrl+C 退出。")
        print("仅在可信局域网内使用。机器人与电脑间音频未加密。")
        print("本地待机，唤醒后上传语音（含唤醒附近几秒），空闲约 30 秒后待机。" if mode == "wake"
              else "直接对话模式，机器人连接后立即上传语音，持续到断开或 Ctrl+C。")
        print("对话将使用你的 MOSS 账户，可能计费。默认不在电脑上保存对话。")
        if profile.voice_name:
            print(f"启动时会查询账号音色列表，精确匹配「{profile.voice_name}」。")
        if mode == "live" and input("输入 Y 开启直接对话：").strip().upper() != "Y":
            return
        key = gateway.local_api_key()
        if key:
            print("已从本机读取 MOSS_API_KEY。")
        else:
            key = pairing.hidden("粘贴 MOSS 实时 API Key（隐藏输入，仅本次有效）：").strip()
        if not key or not key.isascii() or any(c.isspace() or not c.isprintable() for c in key):
            raise board.Stop("密钥格式异常，请仅粘贴密钥本身。")
        try:
            params.edition = voice.resolve(profile, key)
        except ValueError as exc:
            raise board.Stop(str(exc)) from None
    asyncio.run(gateway.run(params, key, matches=matches))


def main(install=False, mode="menu"):
    if not sys.stdin.isatty():
        raise board.Stop("需要本机交互窗口，请让助手重新打开。不要通过聊天输入密钥。")
    print("\n  小纸壳机器人  |  MOSS 实时语音  |  Windows 版\n")
    profile = character.load()
    if install:
        return configure(True)
    if mode == "wifi":
        return configure(False)
    if mode == "chat":
        return launch("wake", lan.choose_host(gateway.PORT))
    print("  1   重新配网并启动（不刷机）")
    print("  2   本地声学测试（会保存三轨录音）")
    print(f"  3   唤醒「{profile.name}」说「{profile.wake_word}」")
    print("  4   直接对话（无需唤醒模型）")
    print("  5   修改名字、唤醒词、性格和音色")
    option = input("\n请选择，直接回车退出：").strip().upper()
    if not option:
        return
    if option == "5":
        print(f"当前性格：{profile.character}\n回车保留原值。名字和唤醒词可以不同。")
        name = input(f"名字（{profile.name}）：").strip() or profile.name
        word = input(f"中文唤醒词（{profile.wake_word}，建议 4 至 6 字）：").strip() or profile.wake_word
        persona = input("新性格（回车保留）：").strip() or profile.character
        choice = input("音色（回车保留，0 默认，1 按名称，2 按 ID）：").strip()
        if choice not in ("", "0", "1", "2"):
            raise board.Stop("未保存，请选 0、1、2 或直接回车。")
        fields = {}
        if choice:
            fields = dict(voice_name="", voice_id="")
        if choice in ("1", "2"):
            value = input("请输入账号中的准确音色名称：" if choice == "1" else "请输入音色 ID，请勿填 API Key：").strip()
            if not value:
                raise board.Stop("音色为空，未保存。")
            fields["voice_name" if choice == "1" else "voice_id"] = value
        try:
            character.configure(profile, name=name, wake_word=word, character=persona, **fields)
        except ValueError as exc:
            raise board.Stop(str(exc)) from None
        print(f"已保存「{name}」，下次启动中转请说「{word}」。无需重新烧录。")
        return
    if option == "1":
        return configure(False)
    if option not in ("2", "3", "4"):
        raise board.Stop("当前工程没有这个选项。")
    host = lan.choose_host(gateway.PORT)
    launch({"2": "acoustic", "3": "wake", "4": "live"}[option], host)


def window_main(mode, folder):
    import ctypes
    import re
    from window import MODES
    if mode not in MODES or not re.fullmatch(r"\.window-[a-z0-9_]+", folder):
        raise board.Stop("安装窗口参数异常。")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise board.Stop("需要独立的本机交互窗口，未操作设备。")
    ctypes.windll.kernel32.SetConsoleTitleW("小纸壳机器人 · " + MODES[mode])
    marker = pairing.ROOT / folder / "ready"
    marker.touch(exist_ok=False)
    main(install=(mode == "install"), mode=mode)


def cli():
    auto = sys.argv[1:2] == ["--window"]
    try:
        if auto:
            window_main(*sys.argv[2:])
        else:
            main(install=sys.argv[1:] == ["--install"])
        return 0
    except (KeyboardInterrupt, EOFError):
        print("已退出。若中途取消写入，请先检查板子状态。")
        return 0
    except board.Stop as exc:
        print(exc)
    except OSError as exc:
        print(f"连接或文件访问失败（{type(exc).__name__}）。检查网卡、端口 48732、USB 串口占用及网络。")
    except Exception as exc:
        print(f"操作结束（{type(exc).__name__}）。检查配对、角色配置、实时权限与音色，必要时选 5 重置音色。")
    if auto and sys.stdin.isatty():
        try:
            input("按回车关闭窗口。")
        except (KeyboardInterrupt, EOFError):
            pass
    return 1


if __name__ == "__main__":
    sys.exit(cli())

"""Compile a fresh ESP-IDF paper image set. This script never opens a serial port."""
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json
import os
import subprocess
import shutil
import sys

ROOT = Path(__file__).resolve().parent
LAYOUT = ((0, "bootloader/bootloader.bin"), (0x8000, "partition_table/partition-table.bin"),
          (0x10000, "paperbot_moss.bin"))
DEST = ROOT / "images" / "c3"


def sources():
    root = ROOT / "firmware"
    selected = ["CMakeLists.txt", "sdkconfig.defaults"] + [
        "main/" + f for f in ("audio.c", "audio.h", "CMakeLists.txt", "face_renderer.h", "main.c",
                              "oled.cpp", "oled.h", "original_faces.h", "follow.cpp", "follow_core.h")]
    return {name: (root / name).read_bytes() for name in selected}


def source_id(parts):
    return sha256(b"".join(name.encode() + b"\0" + sha256(data).digest()
                           for name, data in sorted(parts.items()))).hexdigest()


def load_images(base=DEST):
    record = json.loads((base / "build.json").read_text(encoding="utf8"))
    if not isinstance(record, dict) or record.get("source") != source_id(sources()):
        raise ValueError("工程与编译来源不符。")
    if record.get("profile") != "esp32c3-4MB-paper" or not isinstance(record.get("hashes"), dict):
        raise ValueError("目标不匹配。")
    images = []
    for (addr, name), limit in zip(LAYOUT, [0x8000, 0x1000, 0x100000]):
        data = (base / name).read_bytes()
        if not 32 <= len(data) <= limit or sha256(data).hexdigest() != record["hashes"].get(name):
            raise ValueError("镜像不完整。")
        if addr == 0x8000:
            if data[:2] != b"\xaa\x50":
                raise ValueError("分区表标识错误。")
        elif data[0] != 0xe9 or data[12:14] != b"\x05\x00":
            raise ValueError("非 C3 镜像。")
        if addr == 0 and data[2:4] != b"\x02\x2f":
            raise ValueError("Flash 模式或容量不符。")
        if addr == 0x10000 and (b"PAPERBOT-PROFILE/paper\n" not in data or b"PAPERBOT-FOLLOW/1\n" not in data):
            raise ValueError("缺少纸板版语音或跟手标识。")
        images.append((addr, name, data))
    return images


def build():
    if (ROOT / "target.txt").read_text().strip() != "c3":
        raise ValueError("当前工程没有确认使用同款 C3，停止。")
    if DEST.exists():
        load_images()
        print("已有匹配的本地编译产物，校验通过，未覆盖。")
        return
    if not os.environ.get("IDF_PATH"):
        raise ValueError("请先在 ESP-IDF 6.0.2 环境中运行。")
    cmd = [sys.executable, str(Path(os.environ["IDF_PATH"]) / "tools/idf.py")]
    version = subprocess.check_output([*cmd, "--version"], text=True).strip()
    if "ESP-IDF v6.0.2" not in version:
        raise ValueError("此版要求 ESP-IDF 6.0.2。")
    parts = sources()
    with TemporaryDirectory(prefix="paperbot-c3-") as tmp:
        stage = Path(tmp)
        if not str(stage).isascii():
            raise ValueError("请将本次编译临时目录 TMPDIR 指向纯英文目录，或使用 WSL。")
        for name, data in parts.items():
            (stage / name).parent.mkdir(exist_ok=True, parents=True)
            (stage / name).write_bytes(data)
        subprocess.run([*cmd, "-DIDF_TARGET=esp32c3", "-DPAPERBOT_EDITION=paper", "build"],
                       check=True, cwd=stage)
        out = stage / "build"
        expected = ["--flash-mode", "dio", "--flash-freq", "80m", "--flash-size", "4MB"]
        for addr, name in LAYOUT:
            expected.extend((hex(addr), name))
        if (out / "flash_args").read_text().split() != expected:
            raise ValueError("本次分区、容量或参数不匹配。")
        DEST.parent.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=DEST.parent) as tmp2:
            pending = Path(tmp2) / "checked"
            hashes = {}
            for _, name in LAYOUT:
                (pending / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(out / name, pending / name)
                hashes[name] = sha256((pending / name).read_bytes()).hexdigest()
            meta = dict(profile="esp32c3-4MB-paper", source=source_id(parts), hashes=hashes)
            (pending / "build.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
            load_images(pending)
            pending.rename(DEST)
    print("C3 纸板版编译及三段镜像校验通过。未访问串口。")


if __name__ == "__main__":
    try:
        build()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"未完成编译或校验。{exc}")

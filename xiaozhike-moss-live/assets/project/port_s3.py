"""Create a separate ESP-IDF project, never install an image on a board."""
from pathlib import Path
import argparse
import json
import shutil
import re

ROOT = Path(__file__).resolve().parent
PINS = ("bclk", "ws", "mic_data", "amp_data", "sda", "scl")
# Conservative subset: omit native USB, boot straps, memory buses and default UART pins.
POOL = (set(range(1, 19)) - {3}) | {21, 38, 39, 40, 41, 42, 47, 48}


def validate(d):
    if not isinstance(d, dict) or set(d) != {"board", "target", "flash_mb", "usb", "mic", "amp",
                                             "display", "mic_channel", "pins", "reserved"}:
        raise ValueError("字段不完整或未知，请按 S3 适配说明填写。")
    if not isinstance(d["board"], str) or not d["board"].strip():
        raise ValueError("需要具体板型。")
    if (d["target"], d["usb"], d["mic"], d["amp"], d["display"], d["mic_channel"]) != (
        "esp32s3", "serial-jtag", "INMP441", "MAX98357A", "SSD1306-128x64", "left"
    ):
        raise ValueError("本模板只供原生 USB Serial/JTAG 和指定音频、屏幕组合使用。")
    if type(d["flash_mb"]) is not int or d["flash_mb"] not in (4, 8, 16):
        raise ValueError("请核实 4/8/16 MB Flash。")
    pins = d["pins"]
    if not isinstance(pins, dict) or set(pins) != set(PINS) or not isinstance(d["reserved"], list):
        raise ValueError("需要六个独立信号和板载占用清单。")
    if not all(type(v) is int for v in [*pins.values(), *d["reserved"]]):
        raise ValueError("引脚必须为整数。")
    used = set(pins.values())
    if len(used) != 6 or not used <= POOL or used.intersection(d["reserved"]):
        raise ValueError("引脚重复、保留、被板载外设占用或超出模板已覆盖范围。停止生成。")
    return pins


def create(d, folder=ROOT):
    pins = validate(d)
    dest = folder / "port-s3"
    src = folder / "firmware"
    if dest.exists():
        raise ValueError("port-s3 已有内容，请保留此前适配结果，改用新工程。")
    # Substitution by signal name avoids conflicts when the GPIO order is swapped.
    edits = {}
    for rel, fields in {"main/audio.c": {"bclk":"bclk", "ws":"ws", "din":"mic_data", "dout":"amp_data"},
                        "main/oled.cpp": {"sda_io_num":"sda", "scl_io_num":"scl"}}.items():
        body = (src / rel).read_text(encoding="utf-8")
        for field, key in fields.items():
            body, n = re.subn(r"(\." + field + r"\s*=\s*GPIO_NUM_)\d+", lambda m: m[1] + str(pins[key]), body)
            if n != 1:
                raise ValueError("模板版本有变，请人工核对。")
        edits[rel] = body
    defaults = (src / "sdkconfig.defaults").read_text(encoding="utf-8")
    if defaults.count("CONFIG_ESPTOOLPY_FLASHSIZE_4MB=y") != 1:
        raise ValueError("模板 Flash 配置已变更。")
    edits["sdkconfig.defaults"] = defaults.replace("FLASHSIZE_4MB", f"FLASHSIZE_{d['flash_mb']}MB")
    edits["CMakeLists.txt"] = ('set(IDF_TARGET "esp32s3")\nset(PAPERBOT_EDITION "paper")\n'
                               + (src / "CMakeLists.txt").read_text(encoding="utf-8"))
    dest.mkdir()
    shutil.copytree(src / "main", dest / "main")
    for rel, body in edits.items():
        (dest / rel).write_text(body, encoding="utf-8", newline="\n")
    (dest / "board.json").write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", type=Path)
    args = parser.parse_args()
    try:
        create(json.loads(args.profile.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print("已生成 port-s3 独立源码。仍需按实际板型审核、编译和真机验收，未烧录。")

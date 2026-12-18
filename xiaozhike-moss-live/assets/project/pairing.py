"""Only the local Windows console handles credentials."""
from getpass import getpass, GetPassWarning
from contextlib import ExitStack, contextmanager
from pathlib import Path
import os
import warnings
import secrets
import struct
import sys
import time
import board

ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / ".private"
PAIR = PRIVATE / "pair.bin"


def hidden(prompt):
    if not sys.stdin.isatty():
        raise RuntimeError("需要本机交互窗口来隐藏输入，请勿把密钥发给助手。")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt)


def secret(create=False):
    if create and not PAIR.exists():
        PRIVATE.mkdir(exist_ok=True)
        with PAIR.open("xb") as out:
            out.write(secrets.token_bytes(32))
    if not PAIR.is_file() or PAIR.stat().st_size != 32:
        raise ValueError("本工程尚未配对或配对文件异常。请在「启动小纸壳」选 1 重新配网。")
    return PAIR.read_bytes()


def _reply(wire, expected, *, attempts=1):
    # Ignore interleaved boot logs and delayed replies from previous queries.
    # Only an exact protocol record counts. Never print raw USB data.
    prefix = expected.partition(b"/")[0] + b"/"
    for _ in range(attempts):
        for _ in range(24):
            raw = wire.readline()
            if not raw:
                break
            line = raw.strip()
            if line == expected:
                return True
            if expected != b"SAVED" and line.startswith(prefix):
                raise ValueError("设备的固件标识不匹配，未发送网络信息。请检查是否只接了目标机器人。")
    return False


def is_paper(wire, follow=False):
    wire.reset_input_buffer()
    checks = [(b"MOSS?", b"PAPERBOT-MOSS/1"), (b"PROFILE?", b"PAPERBOT-PROFILE/paper")]
    if follow:
        checks.append((b"FOLLOW?", b"PAPERBOT-FOLLOW/1"))
    for request, reply in checks:
        for _ in range(4):
            wire.write(b"\n" + request + b"\n")
            if _reply(wire, reply):
                break
        else:
            return False
    return True


def read_wifi():
    print("请使用与电脑互通的 2.4 GHz Wi-Fi。密码会显示，录屏请先暂停或遮挡。")
    while True:
        try:
            ssid = input("Wi-Fi 名称：").encode("utf-8")
            password = input("Wi-Fi 密码（明文）：").encode("utf-8")
        finally:
            if os.name == "nt" and sys.stdout.isatty():
                os.system("cls")
        if not 1 <= len(ssid) <= 32 or b"\0" in ssid:
            print("Wi-Fi 名称应为 1 到 32 个字节，请重新填写。")
        elif b"\0" in password or not (not password or 8 <= len(password) <= 63 or
                len(password) == 64 and all(c in b"0123456789abcdefABCDEF" for c in password)):
            print("请检查 Wi-Fi 密码长度。普通密码为 8 到 63 字节，开放网络请留空。")
        else:
            return ssid, password


@contextmanager
def verified_usb(previous, follow):
    """Retry only discovery. Once verified, keep the very same handle through SAVED."""
    import serial
    if follow:
        time.sleep(1.8)
    reason = "设备尚未就绪"
    for attempt in range(12 if follow else 6):
        if attempt:
            time.sleep(.5)
        with ExitStack() as session:
            try:
                current = board.device(previous)
                wire = session.enter_context(serial.Serial(
                    current.port, 115200, timeout=.35, write_timeout=2, dsrdtr=False))
                if not is_paper(wire, follow=follow):
                    reason = "未收到完整的固件标识"
                    continue
                if board.device(current).port != current.port:
                    reason = "设备串口发生变化"
                    continue
            except board.Stop as exc:
                reason = str(exc)
                continue
            except serial.SerialException:
                reason = "串口尚未就绪或被占用"
                continue
            # Keep the caller outside the retry handler. A lost ACK must never
            # cause an automatic second write or a second flash.
            yield wire
            return
    status = "固件已写入并校验。" if follow else ""
    raise ValueError(f"{status}配网未开始。{reason}。未发送 Wi-Fi 信息。请重新插线后只重试配网，无需刷机。")


def provision(previous, host, wifi, follow=False):
    ssid, password = wifi
    data = struct.pack("<33s65s16s32s", ssid, password, host.encode("ascii"), secret(create=True))
    saved = False
    try:
        with verified_usb(previous, follow) as wire:
            print("已识别重启后的语音跟手固件，正在配网。" if follow else "已识别小纸壳，正在重新配网。")
            wire.write(b"CFG1 " + data.hex().encode("ascii") + b"\n")
            saved = _reply(wire, b"SAVED", attempts=8)
    except OSError:
        if not saved:
            raise ValueError("配网时连接中断，保存结果未知。请先确认联网状态，必要时只重试配网，无需刷机。") from None
    if not saved:
        raise ValueError("没有收到配网保存回执。请先确认联网状态，必要时只重试配网，无需刷机。")
    print("设备已保存配置并将重启，联网结果请看中转窗口。")
    time.sleep(.5)

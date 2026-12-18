"""Small private-LAN full-duplex audio gateway for the paper robot."""
import asyncio
from collections import deque
from contextlib import AsyncExitStack, ExitStack, suppress
from datetime import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import wave

import numpy as np
from pywebrtc_audio import AudioProcessor
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from character import PAPER
from pairing import secret
from playback import CAPTURE, Playback, RATE

URL = "wss://api.mosi.cn/v1/realtime?model=moss-live-1.1"
PORT = 48732
IDLE_SECONDS = 30


def sound_check():
    # Generate a local test signal. Never include original recordings in a release.
    t = np.arange(RATE * 18) / RATE
    pulse = np.sin(2 * np.pi * (1.85*t + .18*np.sin(8*t)))**2
    phase = 2 * np.pi * np.cumsum(172 + 60*np.sin(3*t) + 21*np.cos(11*t)) / RATE
    harmonics = sum(np.sin(i * phase) / i for i in range(1, 12))
    return (6000 * pulse * (harmonics + .1*np.random.default_rng(1).standard_normal(len(t)))).astype("<i2").tobytes()


def samples(data):
    return np.frombuffer(data, dtype="<i2")


def volume(pcm, level):
    return (samples(pcm) * level).astype("<i2").tobytes()


async def send_event(ws, event):
    await ws.send(json.dumps(event, separators=(",", ":")))


async def setup_moss(ws, voice_id=None, edition=PAPER):
    async def request(message, expected):
        await send_event(ws, message)
        async with asyncio.timeout(10):
            while True:
                raw = await ws.recv()
                if not isinstance(raw, str):
                    raise ValueError("媒体协商前意外收到音频")
                reply = json.loads(raw)
                action, data = reply.get("action"), reply.get("data") or {}
                if action == "error" or data.get("error"):
                    if expected == "voice_changed":
                        raise ValueError("MOSS 拒绝该音色，请检查本机配置的音色 ID")
                    raise ValueError("MOSS 拒绝会话或音频配置，请核对实时权限和额度")
                if action == expected:
                    return data
    await request({"action": "attach_session"}, "session_attached")
    if voice_id:
        selected = await request({"action": "change_voice", "voice_name": voice_id}, "voice_changed")
        if selected.get("name") != voice_id:
            raise ValueError("MOSS 返回的音色与配置不一致")
        print("MOSS 已应用所选音色。", flush=True)
    data = await request({"action": "media.configure", "playback": "client",
                          "output_audio": {"format": "pcm16", "sample_rate": RATE},
                          "input_audio": {"format": "pcm16"}}, "media.configured")
    out = data.get("output_audio", {})
    if (out.get("format"), out.get("sample_rate"), out.get("channels", 1)) != ("pcm16", RATE, 1):
        raise ValueError("MOSS 未协商为 16 kHz 单声道 PCM")
    instructions = (
        f"用普通话聊天。用户只说唤醒词「{edition.wake_word}」时，简短回应「你好，我是{edition.name}」。"
        "用户在唤醒词后面紧接着提问时，直接回答这个问题。被插话时自然停下并回应对方的新内容。"
    )
    await request({
        "action": "session.update",
        "session": {
            "persona": {
                "name": edition.name,
                "prompt": f"你叫{edition.name}，是用户面前的机器人。"
                          f"说到自己时用「{edition.name}」这个名字。{edition.character}",
            },
            "instructions": instructions,
        },
    }, "session.updated")


async def close_moss(ws):
    try:
        await send_event(ws, {"action": "session.close"})
        async with asyncio.timeout(5):
            async for msg in ws:
                if isinstance(msg, str) and json.loads(msg).get("action") == "session.closed":
                    return
    except (TimeoutError, ConnectionClosed, OSError):
        pass


class RobotAudio:
    def __init__(self, reader):
        self.reader = reader
        self.expected_seq = 0

    async def receive(self):
        async with asyncio.timeout(3):
            block = await self.reader.readexactly(CAPTURE.size)
        seq, epoch, token, end, ref, mic = CAPTURE.unpack(block)
        if seq != self.expected_seq:
            raise ValueError("音频帧序不连续，本次连接结束")
        self.expected_seq = (self.expected_seq + 1) & 0xFFFFFFFF
        return epoch, token, end, ref, mic


async def route(reader, writer, *, ws=None, story=None, record_root=None, level=0.35, delay=0,
                robot=None, epoch=1, startup_audio=(), idle_seconds=None):
    play = Playback()
    play.epoch = epoch
    ap = AudioProcessor(sample_rate=RATE, echo_cancellation=True, noise_suppression=False,
                        auto_gain_control=False, stream_delay_ms=delay)
    loop = asyncio.get_running_loop()
    last_activity = loop.time()
    user_speaking = False
    idle_reached = False
    backlog = deque(startup_audio)
    diagnostic = ws is None
    key = ("local", "story")
    if diagnostic:
        play.add(key, "story", volume(story, level))
        play.done(key)
    silence_tail = None

    async def events(items):
        nonlocal silence_tail
        for item in items:
            if ws is not None:
                await send_event(ws, item)
            elif item["action"] == "playback.completed":
                silence_tail = 200

    async def stop_reply(reply_key):
        command, receipts = play.stop(reply_key)
        if command:
            writer.write(command)
            await writer.drain()
        await events(receipts)

    async def upstream():
        nonlocal last_activity, user_speaking
        pending = None
        async for msg in ws:
            if isinstance(msg, bytes):
                if pending is None:
                    raise ValueError("音频缺少片段标识")
                reply_key, name = pending
                pending = None
                await events(play.add(reply_key, name, volume(msg, level)))
                continue
            e = json.loads(msg)
            action = e.get("action")
            d = e.get("data") or {}
            if action == "input.speech.started":
                user_speaking = True
                last_activity = loop.time()
            elif action in ("input.speech.stopped", "input.transcript.done", "input.completed"):
                user_speaking = False
                last_activity = loop.time()
            elif action in ("response.created", "response.audio.started", "response.audio.done"):
                last_activity = loop.time()
            if action in ("response.audio.context", "response.audio.done", "response.audio.stop"):
                reply_key = (d["run_id"], d["turn_id"])
                if action == "response.audio.context":
                    if pending is not None:
                        raise ValueError("音频片段顺序错误")
                    pending = (reply_key, d["chunk_id"])
                elif action == "response.audio.done":
                    await events(play.done(reply_key))
                else:
                    await stop_reply(reply_key)
                    print("模型判定插话，已请求停播。", flush=True)
            elif action == "error":
                raise ValueError("实时服务报错，请核对模型权限和余额")
            elif action == "session.closed":
                return

    with ExitStack() as stack:
        tracks = []
        if record_root is not None:
            folder = Path(record_root) / (datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2))
            folder.mkdir(parents=True)
            print(f"三条录音将保存在 {folder}", flush=True)
            for name in ("speaker", "mic", "clean"):
                track = stack.enter_context(wave.open(str(folder / (name + ".wav")), "wb"))
                track.setparams((1, 2, RATE, 0, "NONE", ""))
                tracks.append(track)

        async def device():
            nonlocal silence_tail, last_activity, idle_reached
            while True:
                epoch, token, end, ref, mic = await robot.receive()
                clean = ap.process(samples(mic), samples(ref)).tobytes()
                if token:
                    last_activity = loop.time()
                for track, data in zip(tracks, (ref, mic, clean)):
                    track.writeframesraw(data)
                await events(play.confirm(epoch, token, end))
                if not diagnostic:
                    backlog.append(clean)
                    # Catch up the speech captured during wake recognition and connection.
                    packet = backlog.popleft()
                    if backlog:
                        packet += backlog.popleft()
                    await ws.send(packet)
                for packet in play.fill():
                    writer.write(packet)
                await writer.drain()
                if (idle_seconds is not None and not play.inflight and not backlog
                        and not user_speaking and loop.time() - last_activity >= idle_seconds):
                    idle_reached = True
                    return
                if silence_tail is not None:
                    silence_tail -= 1
                    if not silence_tail:
                        print("测试声音播放结束，三轨录音已采集。", flush=True)
                        return

        if robot is None:
            robot = RobotAudio(reader)
            writer.write(b"R")
            await writer.drain()
        tasks = [asyncio.create_task(device())]
        if ws is not None:
            tasks.append(asyncio.create_task(upstream()))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    if idle_seconds is not None and not idle_reached:
        raise ConnectionError("MOSS 会话结束，等待设备重连")
    return play.epoch


async def receive_during(robot, operation, keep=None):
    """Drain the robot continuously while the cloud connection opens or closes."""
    async def capture():
        while True:
            _, _, _, _, mic = await robot.receive()
            if keep is not None:
                keep.append(mic)

    capture_task = asyncio.create_task(capture())
    cloud_task = asyncio.create_task(operation)
    try:
        await asyncio.wait((capture_task, cloud_task), return_when=asyncio.FIRST_COMPLETED)
        if capture_task.done():
            capture_task.result()
        return cloud_task.result()
    finally:
        capture_task.cancel()
        cloud_task.cancel()
        await asyncio.gather(capture_task, cloud_task, return_exceptions=True)


def moss_connection(url, key):
    return connect(url, additional_headers={"Authorization": "Bearer " + key},
                   proxy=None if url.startswith("ws://127.0.0.1:") else True,
                   max_size=8*1024*1024, compression=None, open_timeout=10, close_timeout=2)


async def wake_link(reader, writer, args, url, key, matches, edition=PAPER):
    from wake import wait_for_wake

    robot = RobotAudio(reader)
    writer.write(b"R")
    await writer.drain()
    epoch = 1
    while True:
        print(f"{edition.name}待机中。请说「{edition.wake_word}」。", flush=True)
        startup_audio = await wait_for_wake(robot, matches)
        print("已听到唤醒词，正在连接 MOSS。", flush=True)
        async with AsyncExitStack() as cloud:
            async def open_ready():
                ws = await cloud.enter_async_context(moss_connection(url, key))
                await setup_moss(ws, edition.voice_id, edition)
                return ws

            ws = await receive_during(robot, open_ready(), keep=startup_audio)
            print(f"{edition.name}已唤醒，可以聊天。", flush=True)
            try:
                epoch = await route(reader, writer, ws=ws, level=args.volume, delay=args.delay_ms,
                                    robot=robot, epoch=epoch, startup_audio=startup_audio,
                                    idle_seconds=IDLE_SECONDS)
            except BaseException:
                await close_moss(ws)
                raise
            else:
                await receive_during(robot, close_moss(ws))
                print(f"{edition.name}已空闲 {IDLE_SECONDS} 秒，MOSS 会话已结束。", flush=True)


async def run(args, key=None, *, url=URL, matches=None):
    auth = secret()
    story = sound_check() if args.mode == "acoustic" else None
    finished = asyncio.Event()
    active = {}
    failure = []
    wake_mode = args.mode == "wake"
    if wake_mode and matches is None:
        from wake import WakeRecognizer
        matches = WakeRecognizer(wake_word=args.edition.wake_word).stream

    async def client(reader, writer):
        connection_slot = None
        try:
            nonce = secrets.token_bytes(32)
            writer.write(nonce)
            await writer.drain()
            handshake = await asyncio.wait_for(reader.readexactly(64), 5)
            challenge = nonce + handshake[:32]
            digest = lambda role: hmac.digest(auth, role + challenge, hashlib.sha256)
            if not hmac.compare_digest(digest(b"P"), handshake[32:]):
                print("配对未通过，请检查是否为纸板版 MOSS 固件并重新配网。", flush=True)
                return
            slot = b"P"
            if slot in active:
                return
            active[slot] = asyncio.current_task()
            connection_slot = slot
            edition = args.edition
            writer.get_extra_info("socket").setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            writer.write(digest(b"S"))
            await writer.drain()
            print(f"{edition.name}已连接。", flush=True)
            options = dict(story=story, level=args.volume, delay=args.delay_ms,
                           record_root=args.record_dir if story is not None else None)
            if story is not None:
                await route(reader, writer, **options)
            elif wake_mode:
                await wake_link(reader, writer, args, url, key,
                                lambda: matches(edition.wake_word), edition)
            else:
                async with moss_connection(url, key) as ws:
                    try:
                        await setup_moss(ws, edition.voice_id, edition)
                        print("MOSS 已就绪，可以与机器人说话。Ctrl+C 结束会话。", flush=True)
                        await route(reader, writer, ws=ws, **options)
                    finally:
                        await close_moss(ws)
        except asyncio.CancelledError:
            # Shutdown has already canceled the dialogue and released its MOSS session.
            pass
        except Exception as ex:
            if connection_slot is not None:
                if wake_mode:
                    print(f"连接已结束（{type(ex).__name__}）。请检查网络、实时权限和音色。等待设备重连。", flush=True)
                else:
                    failure.append(ex)
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
            if connection_slot is not None:
                active.pop(connection_slot, None)
                if not wake_mode:
                    finished.set()

    async with await asyncio.start_server(client, args.bind, PORT) as server:
        print(f"等待原机连接 {args.bind}:{PORT}，Ctrl+C 退出。", flush=True)
        try:
            await finished.wait()
        finally:
            server.close()
            tasks = tuple(active.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    if failure:
        raise failure[0]


def local_api_key():
    key = os.getenv("MOSS_API_KEY")
    if not key and sys.platform == "win32":
        import winreg

        with suppress(FileNotFoundError):
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as env:
                key, _ = winreg.QueryValueEx(env, "MOSS_API_KEY")
    return str(key or "").strip()

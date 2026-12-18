import asyncio
from collections import deque
import json
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from websockets.asyncio.server import serve

import gateway
from dataclasses import replace
from character import PAPER
from playback import CAPTURE, RATE, RENDER, ZERO
from pathlib import Path
import tempfile
import models


class ModelTests(unittest.TestCase):
    def test_local_wake_engine_in_chinese_temp(self):
        if not models.valid():
            self.skipTest("Optional model not installed")
        from wake import WakeRecognizer
        with tempfile.TemporaryDirectory(prefix="中文测试-") as temp:
            with patch.object(tempfile, "tempdir", str(Path(temp).absolute())):
                detector = WakeRecognizer().stream()
                self.assertFalse(detector(ZERO))


class StandbyTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_wakes_idle_and_interrupt_on_same_robot_connection(self):
        finished = [asyncio.Event(), asyncio.Event()]
        counts = []
        stop_receipts = []
        errors = []
        wake_signal = struct.pack("<h", 1200) * 160
        voices = ["demo-voice", "demo-voice"]

        async def wait_wake(robot, matches):
            while True:
                _, _, _, _, mic = await robot.receive()
                if mic == wake_signal:
                    return deque([mic], maxlen=40)

        async def moss(ws):
            index = len(counts)
            counts.append(0)
            last_playback = None
            loop = asyncio.get_running_loop()

            async def send(action, **data):
                await ws.send(json.dumps(dict(action=action, data=data)))

            async def reply(name, length, done=False):
                await send("response.audio.context", run_id=name, turn_id=name, chunk_id="one")
                await ws.send(struct.pack("<h", 1500) * length)
                if done:
                    await send("response.audio.done", run_id=name, turn_id=name)

            self.assertEqual(json.loads(await ws.recv())["action"], "attach_session")
            await send("session_attached")
            change_voice = json.loads(await ws.recv())
            self.assertEqual(change_voice, {"action": "change_voice", "voice_name": voices[index]})
            await send("voice_changed", name=voices[index])
            self.assertEqual(json.loads(await ws.recv())["action"], "media.configure")
            await send("media.configured", output_audio=dict(format="pcm16", sample_rate=RATE))
            update = json.loads(await ws.recv())
            self.assertEqual(update["action"], "session.update")
            self.assertEqual(update["session"]["persona"]["name"], "小纸壳机器人")
            await send("session.updated", error="")
            async for msg in ws:
                if isinstance(msg, bytes):
                    counts[index] += 1
                    if counts[index] == 1:
                        await reply("old" if index == 0 else "second",
                                    16000 if index == 0 else 420, done=index > 0)
                    elif index == 0 and counts[index] == 12:
                        await send("response.audio.stop", run_id="old", turn_id="old")
                else:
                    event = json.loads(msg)
                    if event["action"] == "playback.stopped":
                        stop_receipts.append(event["run_id"])
                        await reply("after-interrupt", 450, done=True)
                    if event["action"] == "playback.completed":
                        last_playback = loop.time()
                    if event["action"] == "session.close":
                        self.assertIsNotNone(last_playback, (counts, stop_receipts))
                        self.assertGreaterEqual(loop.time() - last_playback, 0.15)
                        await send("session.closed")
                        finished[index].set()
                        break

        async with serve(moss, "127.0.0.1", 0) as cloud:
            url = "ws://127.0.0.1:" + str(cloud.sockets[0].getsockname()[1])
            connected = asyncio.Event()

            async def bridge(reader, writer):
                try:
                    await gateway.wake_link(reader, writer, SimpleNamespace(volume=.35, delay_ms=0),
                                            url, "mock", None, replace(PAPER, voice_id=voices[0]))
                except (EOFError, OSError):
                    pass
                except Exception as exc:
                    errors.append(exc)
                finally:
                    writer.close()
                    await writer.wait_closed()
                    connected.set()

            with patch("wake.wait_for_wake", wait_wake), patch.object(gateway, "IDLE_SECONDS", .18):
                async with await asyncio.start_server(bridge, "127.0.0.1", 0) as server:
                    r, w = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
                    self.assertEqual(await r.readexactly(1), b"R")
                    ring = deque()
                    wake_now = asyncio.Event()

                    async def down():
                        while True:
                            packet = RENDER.unpack(await r.readexactly(RENDER.size))
                            if packet[1] == 0:
                                ring.clear()
                            ring.append(packet)

                    async def up():
                        epoch = 1
                        for seq in range(500):
                            epoch, token, end, ref = ring.popleft() if ring else (epoch, 0, 0, ZERO)
                            mic = wake_signal if wake_now.is_set() else ZERO
                            wake_now.clear()
                            w.write(CAPTURE.pack(seq, epoch, token, end, ref, mic))
                            await w.drain()
                            await asyncio.sleep(.01)

                    tasks = (asyncio.create_task(down()), asyncio.create_task(up()))
                    try:
                        await asyncio.sleep(.05)
                        self.assertFalse(counts)
                        for voice, done in zip(voices, finished):
                            wake_now.set()
                            try:
                                await asyncio.wait_for(done.wait(), 3)
                            except TimeoutError:
                                if errors:
                                    raise errors[0]
                                raise
                            await asyncio.sleep(.06)
                        self.assertEqual(len(counts), 2)
                        self.assertEqual(stop_receipts, ["old"])
                        self.assertFalse(errors)
                    finally:
                        for task in tasks:
                            task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
                        w.close()
                        await w.wait_closed()
                        await asyncio.wait_for(connected.wait(), 2)

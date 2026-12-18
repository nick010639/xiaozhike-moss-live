import asyncio
from collections import deque
import hmac
import hashlib
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave
import numpy as np
from websockets.asyncio.server import serve

import gateway
from gateway import AudioProcessor, sound_check, samples
from playback import CAPTURE, FRAME, Playback, RATE, RENDER, ZERO


class PlaybackTests(unittest.TestCase):
    def test_stop_only_discards_target_and_waits_for_dma(self):
        p = Playback()
        a, b = ("r1", "t1"), ("r2", "t2")
        p.add(a, "head", bytes(320))
        p.add(a, "tail", bytes(3000))
        p.add(b, "next", bytes(76))
        frames = [RENDER.unpack(x) for x in p.fill()]
        ack = p.confirm(*frames[0][:3])
        self.assertEqual(ack[0]["chunk_id"], "head")
        marker, receipts = p.stop(a)
        self.assertFalse(receipts)
        self.assertFalse(list(p.fill()))
        p.confirm(*frames[1][:3])
        self.assertFalse(p.add(a, "stale", bytes(320)))
        ack = p.confirm(*RENDER.unpack(marker)[:3])
        self.assertEqual((ack[0]["action"], ack[0]["played_audio_ms"]), ("playback.stopped", 10))
        self.assertEqual(p.done(b), [])
        [(epoch, token, end, pcm)] = [RENDER.unpack(f) for f in p.fill()]
        self.assertEqual((epoch, end), (2, 38))
        self.assertEqual([e["action"] for e in p.confirm(epoch, token, end)],
                         ["playback.chunk.completed", "playback.completed"])


class AcousticTests(unittest.TestCase):
    def test_echo_only_and_double_talk(self):
        story = samples(sound_check()).astype(float) / 2
        n = min(18 * RATE, len(story) // FRAME * FRAME)
        ref = story[:n]
        near = np.zeros(n)
        near[10*RATE:15*RATE] = story[-5*RATE:][::-1] * 0.45
        echo = np.zeros(n)
        echo[48:] = ref[:-48] * 0.7
        echo[120:] += ref[:-120] * 0.2
        mic = (near + echo).astype(np.int16)
        ap = AudioProcessor(sample_rate=RATE, echo_cancellation=True, noise_suppression=False,
                            auto_gain_control=False, stream_delay_ms=0)
        clean = np.concatenate([ap.process(mic[i:i+FRAME], ref[i:i+FRAME].astype(np.int16))
                                for i in range(0, n, FRAME)]).astype(float)
        region = slice(6*RATE, 10*RATE)
        def energy(values):
            return np.mean(values.astype(float)**2) + 1.e-9
        suppression = 10 * np.log10(energy(mic[region]) / energy(clean[region]))
        # AEC and filter banks may delay the clean stream slightly.
        start, stop = 11*RATE, 14*RATE
        target = near[start:stop]
        out = clean[start-400:stop+400]
        score = np.max(np.correlate(out, target, "valid")) / np.sqrt(np.sum(target**2)*np.sum(out**2))
        print(f"合成回声衰减 {suppression:.1f} dB，同时发声的测试信号相关系数 {score:.2f}")
        self.assertGreater(suppression, 10)
        self.assertGreater(score, 0.5)


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def test_realtime_interrupt_over_both_sockets(self):
        got_stop = asyncio.Event()
        got_completed = asyncio.Event()
        closed = asyncio.Event()
        receipts = []
        async def fake_moss(ws):
            async def send(action, **data):
                await ws.send(json.dumps(dict(action=action, data=data)))
            async def audio(r, c, n):
                await send("response.audio.context", run_id=r, turn_id=r, chunk_id=c)
                await ws.send(struct.pack("<h", 1800) * n)
            self.assertEqual(json.loads(await ws.recv())["action"], "attach_session")
            await send("session_attached")
            self.assertEqual(json.loads(await ws.recv())["output_audio"]["sample_rate"], RATE)
            await send("media.configured", output_audio=dict(format="pcm16", sample_rate=RATE))
            update = json.loads(await ws.recv())
            self.assertEqual(update["session"]["persona"]["name"], "小纸壳机器人")
            await send("session.updated", error="")
            count = 0
            async for msg in ws:
                if isinstance(msg, bytes):
                    self.assertEqual(len(msg), 320)
                    count += 1
                    if count == 1:
                        await audio("old", "one", 16000)
                    if count == 14:
                        await send("response.audio.stop", run_id="old", turn_id="old")
                else:
                    e = json.loads(msg)
                    receipts.append(e)
                    if e["action"] == "playback.stopped":
                        got_stop.set()
                        await audio("old", "late", 1600)
                        await audio("new", "two", 399)
                        await send("response.audio.done", run_id="new", turn_id="new")
                    if e["action"] == "playback.completed":
                        got_completed.set()
                    if e["action"] == "session.close":
                        await send("session.closed")
                        closed.set()
                        break
        async with serve(fake_moss, "127.0.0.1", 0) as upstream:
            url = "ws://127.0.0.1:" + str(upstream.sockets[0].getsockname()[1])
            key = bytes(range(32))
            # Pick an unused port for the local gateway.
            import socket
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            args = SimpleNamespace(mode="live", edition=gateway.PAPER, volume=0.4, delay_ms=0, bind="127.0.0.1")
            with patch.object(gateway, "secret", return_value=key), patch.object(gateway, "PORT", port):
                host = asyncio.create_task(gateway.run(args, "mock-key", url=url))
                try:
                    for _ in range(100):
                        try:
                            reader, writer = await asyncio.open_connection("127.0.0.1", port)
                            break
                        except ConnectionRefusedError:
                            await asyncio.sleep(.01)
                    nonce = await reader.readexactly(32)
                    device_nonce = bytes(reversed(key))
                    sign = lambda role: hmac.digest(key, role + nonce + device_nonce, hashlib.sha256)
                    writer.write(device_nonce + sign(b"P"))
                    self.assertEqual(await reader.readexactly(32), sign(b"S"))
                    self.assertEqual(await reader.readexactly(1), b"R")
                    ring = deque()
                    async def down():
                        while True:
                            packet = RENDER.unpack(await reader.readexactly(RENDER.size))
                            if packet[1] == 0:
                                ring.clear()
                            ring.append(packet)
                    rx = asyncio.create_task(down())
                    try:
                        epoch = 1
                        last_old_end = 0
                        for i in range(160):
                            packet = ring.popleft() if ring else (epoch, 0, 0, ZERO)
                            epoch, tok, end, ref = packet
                            if tok and epoch == 1:
                                last_old_end = end
                            writer.write(CAPTURE.pack(i, epoch, tok, end, ref, ZERO))
                            await writer.drain()
                            await asyncio.sleep(.005)
                            if got_completed.is_set():
                                break
                        self.assertTrue(got_stop.is_set() and got_completed.is_set())
                        stopped = next(e for e in receipts if e["action"] == "playback.stopped")
                        self.assertEqual(stopped["played_audio_ms"], last_old_end//16)
                        self.assertNotIn("late", [e.get("chunk_id") for e in receipts])
                    finally:
                        rx.cancel()
                        await asyncio.gather(rx, return_exceptions=True)
                        writer.close()
                        await writer.wait_closed()
                    with self.assertRaises(asyncio.IncompleteReadError):
                        await asyncio.wait_for(host, 3)
                    self.assertTrue(closed.is_set())
                finally:
                    host.cancel()
                    await asyncio.gather(host, return_exceptions=True)

    async def test_acoustic_trace_files(self):
        pcm = (np.arange(396, dtype=np.int16) * 3).tobytes()
        with tempfile.TemporaryDirectory() as tmp:
            done = asyncio.get_running_loop().create_future()
            async def gateway_side(r, w):
                try:
                    await gateway.route(r, w, story=pcm, record_root=tmp, level=1)
                    done.set_result(None)
                except Exception as exc:
                    done.set_exception(exc)
                finally:
                    w.close()
            async with await asyncio.start_server(gateway_side, "127.0.0.1", 0) as server:
                r,w = await asyncio.open_connection("127.0.0.1",server.sockets[0].getsockname()[1])
                self.assertEqual(await r.readexactly(1), b"R")
                w.write(CAPTURE.pack(0,0,0,0,ZERO,ZERO))
                for seq in range(1,4):
                    packet = RENDER.unpack(await r.readexactly(RENDER.size))
                    w.write(CAPTURE.pack(seq,*packet,ZERO))
                for seq in range(4,204):
                    w.write(CAPTURE.pack(seq,1,0,0,ZERO,ZERO))
                await w.drain()
                await asyncio.wait_for(done, 4)
                w.close()
                await w.wait_closed()
                for name in ("speaker", "mic", "clean"):
                    [path] = Path(tmp).glob("*/"+name+".wav")
                    with wave.open(str(path)) as track:
                        self.assertEqual(track.getframerate(), RATE)
                        self.assertGreater(track.getnframes(), 32000)
                        if name == "speaker":
                            self.assertEqual(track.readframes(160+396)[320:], pcm)

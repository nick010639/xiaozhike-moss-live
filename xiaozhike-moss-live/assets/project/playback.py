"""Account for playback only when the C3 reports a transmitted DMA frame."""
from collections import OrderedDict, deque
from dataclasses import dataclass, field
import struct

FRAME = 160
RATE = 16000
# The C3 can hold 16 pending frames. Leave space while buffering LAN jitter.
PLAYBACK_WINDOW = 14
RENDER = struct.Struct("<III320s")
CAPTURE = struct.Struct("<IIII320s320s")
ZERO = bytes(320)


@dataclass
class Chunk:
    name: str
    pcm: bytes
    sent: int = 0
    played: int = 0


@dataclass
class Reply:
    chunks: dict = field(default_factory=dict)
    done: bool = False
    stopping: bool = False


class Playback:
    def __init__(self):
        self.epoch = 1
        self.next_id = 1
        self.replies = OrderedDict()
        self.closed = deque(maxlen=256)
        self.inflight = 0
        self.stop_epoch = None

    def add(self, key, name, pcm):
        if key in self.closed:
            return []
        reply = self.replies.setdefault(key, Reply())
        if reply.stopping:
            return []
        if len(pcm) % 2 or reply.done:
            raise ValueError("无效的 PCM 片段或片段顺序")
        if sum(len(c.pcm) for r in self.replies.values() for c in r.chunks.values()) + len(pcm) > RATE * 2 * 120:
            raise ValueError("待播音频超过两分钟")
        token = self.next_id
        self.next_id += 1
        reply.chunks[token] = Chunk(name, pcm)
        return self._settle(key)

    def done(self, key):
        if key in self.closed:
            return []
        self.replies.setdefault(key, Reply()).done = True
        return self._settle(key)

    @staticmethod
    def event(key, action, **fields):
        return dict(action=action, run_id=key[0], turn_id=key[1], **fields)

    def _close(self, key):
        del self.replies[key]
        self.closed.append(key)

    def _settle(self, key):
        reply = self.replies[key]
        events = []
        while reply.chunks:
            token, c = next(iter(reply.chunks.items()))
            if c.played * 2 != len(c.pcm):
                break
            events.append(self.event(key, "playback.chunk.completed", chunk_id=c.name))
            del reply.chunks[token]
        if reply.done and not reply.stopping and not reply.chunks:
            events.append(self.event(key, "playback.completed"))
            self._close(key)
        return events

    def stop(self, key):
        if key in self.closed:
            return None, []
        reply = self.replies.setdefault(key, Reply())
        if reply.stopping:
            return None, []
        reply.stopping = True
        if next(iter(self.replies)) != key or not self.inflight:
            head = next(iter(reply.chunks.values()), None)
            ms = head.played * 1000 // RATE if head else 0
            self._close(key)
            return None, [self.event(key, "playback.stopped", played_audio_ms=ms)]
        self.epoch += 1
        self.stop_epoch = key
        return RENDER.pack(self.epoch, 0, 0, ZERO), []

    def confirm(self, epoch, token, end):
        if self.stop_epoch and epoch == self.epoch:
            key = self.stop_epoch
            head = next(iter(self.replies[key].chunks.values()), None)
            ms = head.played * 1000 // RATE if head else 0
            self._close(key)
            self.stop_epoch = None
            self.inflight = 0
            return [self.event(key, "playback.stopped", played_audio_ms=ms)]
        if not token:
            return []
        key = next(iter(self.replies))
        c = self.replies[key].chunks[token]
        if not c.played < end <= c.sent or not self.inflight:
            raise ValueError("播放游标不连续")
        c.played = end
        self.inflight -= 1
        return self._settle(key)

    def fill(self):
        if self.stop_epoch or not self.replies:
            return
        reply = next(iter(self.replies.values()))
        for token, c in reply.chunks.items():
            while self.inflight < PLAYBACK_WINDOW and c.sent * 2 < len(c.pcm):
                block = c.pcm[c.sent * 2:(c.sent + FRAME) * 2]
                c.sent += len(block) // 2
                self.inflight += 1
                yield RENDER.pack(self.epoch, token, c.sent, block.ljust(320, b"\0"))
            if self.inflight >= PLAYBACK_WINDOW:
                break

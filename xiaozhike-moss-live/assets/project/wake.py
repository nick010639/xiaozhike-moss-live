"""Recognize the wake phrase from the robot's PCM on the local computer."""
from collections import deque
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import numpy as np

from character import load, keyword_lines
from playback import RATE

ROOT = Path(__file__).resolve().parent
MODEL_FILES = ("tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx")


class WakeRecognizer:
    def __init__(self, model_path=None, wake_word=None):
        from sherpa_onnx import KeywordSpotter

        path = Path(model_path or ROOT / "wake-model").expanduser()
        if any(not (path / file).is_file() for file in MODEL_FILES):
            raise ValueError("找不到完整的本地中文唤醒模型，请检查 wake-model。")

        self.word = load().wake_word if wake_word is None else wake_word
        lines = keyword_lines(self.word, path / "tokens.txt")
        # Keep every ONNX path ASCII, including on Windows with Chinese user names.
        with TemporaryDirectory(prefix="paperbot-kws-", dir=".") as temp:
            staging = Path(Path(temp).name)
            if Path.cwd().resolve() == ROOT and path.resolve() == ROOT / "wake-model":
                path = Path("wake-model")
            elif not str(path).isascii():
                for file in MODEL_FILES:
                    copyfile(path / file, staging / file)
                path = staging
            keywords = staging / "keywords.txt"
            keywords.write_text(lines, encoding="utf-8", newline="\n")
            self.spotter = self._load(KeywordSpotter, path, keywords)

    @staticmethod
    def _load(spotter, path, keywords):
        return spotter(
            tokens=str(path / "tokens.txt"),
            encoder=str(path / "encoder.int8.onnx"),
            decoder=str(path / "decoder.int8.onnx"),
            joiner=str(path / "joiner.int8.onnx"),
            keywords_file=str(keywords),
            num_threads=1,
            sample_rate=RATE,
        )

    def stream(self, wake_word=None):
        if wake_word is not None and wake_word != self.word:
            raise ValueError("唤醒词已变更，请重启中转。")
        detect = self._detector()
        return lambda pcm: bool(detect(pcm))

    def _detector(self):
        spotter = self.spotter
        stream = spotter.create_stream()

        def matches(pcm):
            audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            stream.accept_waveform(RATE, audio)
            while spotter.is_ready(stream):
                spotter.decode_stream(stream)
                result = spotter.get_result(stream)
                if result:
                    spotter.reset_stream(stream)
                    return result
            return ""

        return matches


async def wait_for_wake(robot, new_stream):
    matches = new_stream()
    leading = deque(maxlen=200)
    while True:
        _, _, _, _, mic = await robot.receive()
        leading.append(mic)
        if matches(mic):
            # Keep receiving during the MOSS handshake so a question right
            # after the wake word reaches the same session.
            return deque(leading, maxlen=400)

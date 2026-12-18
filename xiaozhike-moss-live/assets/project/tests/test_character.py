import asyncio
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, AsyncMock
from contextlib import redirect_stdout

import character
import gateway
import models
import start
import voice


class CustomTests(unittest.TestCase):
    def test_legacy_settings_and_partial_edit(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "character.json"
            path.write_text(json.dumps(dict(name="小布丁", character="爱笑", voice_id="sample-one")), encoding="utf8")
            old = character.load(path)
            self.assertEqual(old.wake_word, "你好，小纸壳")
            profile = character.configure(old, file=path, wake_word="小白小白", check=False)
            self.assertEqual(profile.name, old.name)
            self.assertEqual(profile.voice_id, old.voice_id)
            self.assertEqual(character.load(path), profile)
            for word in ("", "啊", "Hello", "小白@123", "小白\n小白", "小" * 13):
                with self.assertRaises(ValueError):
                    character.configure(old, file=path, wake_word=word, check=False)
                self.assertEqual(character.load(path), profile)

    def test_keyword_pronunciation(self):
        lines = character.keyword_lines("你好，小布丁")
        self.assertIn("n ǐ h ǎo x iǎo b ù d īng @你好小布丁", lines)
        self.assertIn("n í h ǎo", lines)
        self.assertEqual(character.keyword_lines("你好 小布丁！"), lines)
        self.assertEqual(character.keyword_lines("小白小白").count("@"), 1)
        self.assertIn("x iáo zh ǐ k é", character.keyword_lines("你好小纸壳"))
        with TemporaryDirectory() as tmp:
            tokens = Path(tmp) / "tokens.txt"
            tokens.write_text("x 0\n", encoding="utf8")
            with self.assertRaises(ValueError):
                character.keyword_lines("小布丁", tokens)

    def test_no_ambiguous_or_invented_voice(self):
        p = character.Character(voice_name="春风")
        row = dict(name="春风", id="example-one")
        with patch("voice.fetch") as fetch:
            self.assertIs(voice.resolve(character.PAPER, "fake"), character.PAPER)
            fetch.assert_not_called()
            fetch.return_value = dict(data=[], has_more=False)
            with self.assertRaises(ValueError):
                voice.resolve(p, "fake")
            fetch.return_value = dict(data=[row, dict(row, id="example-two")], has_more=False)
            with self.assertRaises(ValueError):
                voice.resolve(p, "fake")
        with patch("voice.fetch", side_effect=[dict(data=[dict(name="风",id="other")], has_more=True),
                                               dict(data=[row], has_more=False)]):
            self.assertEqual(voice.resolve(p, "fake").voice_id, "example-one")

    def test_persona_and_voice_on_wire(self):
        profile = character.Character("小布丁", "喜欢讲笑话", "test-voice", "小星星，起床啦")
        ws = AsyncMock()
        ws.recv.side_effect = [json.dumps(dict(action=a, data=d)) for a,d in [
            ("session_attached",{}), ("voice_changed",{"name":"test-voice"}),
            ("media.configured",{"output_audio":{"sample_rate":16000,"format":"pcm16"}}), ("session.updated",{})]]
        asyncio.run(gateway.setup_moss(ws, profile.voice_id, profile))
        sent = [json.loads(call.args[0]) for call in ws.send.await_args_list]
        self.assertEqual(sent[1], dict(action="change_voice", voice_name="test-voice"))
        session = sent[-1]["session"]
        self.assertEqual(session["persona"]["name"], "小布丁")
        self.assertIn("喜欢讲笑话", session["persona"]["prompt"])
        self.assertIn("小星星，起床啦", session["instructions"])

    def test_menu_saves_four_fields(self):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "target.txt").write_text("c3")
            answers = ["5","小布丁","你好，小布丁","开朗幽默","1","春风"]
            with patch("start.sys.stdin.isatty",return_value=True), patch("pairing.ROOT",Path(tmp)), \
                    patch("builtins.input",side_effect=answers), patch("character.configure") as save, \
                    redirect_stdout(io.StringIO()):
                start.main()
            self.assertEqual(save.call_args.kwargs, dict(name="小布丁",wake_word="你好，小布丁",
                             character="开朗幽默", voice_name="春风", voice_id=""))

    @unittest.skipUnless(models.valid(), "optional model not installed")
    def test_nondefault_detector_matches_profile(self):
        from wake import WakeRecognizer
        for word in ["你好，小布丁", "小星星，起床啦", "小白小白"]:
            detector = WakeRecognizer(wake_word=word)
            self.assertFalse(detector.stream(word)(bytes(320)))
            with self.assertRaises(ValueError):
                detector.stream("你好，小纸壳")

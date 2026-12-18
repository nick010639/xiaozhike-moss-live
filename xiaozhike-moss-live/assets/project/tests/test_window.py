"""No physical USB, network or desktop windows are used by these tests."""
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock
import io
import sys
import unittest

import board
import start
import window


class OpeningTests(unittest.TestCase):
    def test_wait_only_during_initial_detection(self):
        target = board.Target("COM7", ("serial", "simulated"))
        with patch("board.device", side_effect=[board.WaitForUSB("waiting"), board.WaitForUSB("waiting"),
                    board.WaitForUSB("multiple"), target]), patch("board.time.sleep") as sleep, \
                patch("builtins.input", side_effect=AssertionError("no prompts")), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(board.wait_for_usb(), target)
            self.assertEqual(sleep.call_count, 3)
            self.assertEqual(out.getvalue().count("waiting"), 1)
        with patch("board.device", side_effect=board.Stop("identity changed")), patch("board.time.sleep") as sleep:
            with self.assertRaises(board.Stop):
                board.wait_for_usb()
            sleep.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "requires Windows console API")
    def test_new_console_does_not_share_captured_streams(self):
        with TemporaryDirectory(prefix="test window ") as tmp, patch("window.ROOT", Path(tmp)), \
                patch("window.subprocess.Popen") as create, redirect_stdout(io.StringIO()):
            (Path(tmp) / "target.txt").write_text("c3")
            def simulated_child(cmd, **kwargs):
                self.assertEqual(cmd[0], sys.executable)
                self.assertEqual(cmd[4:7], [str(Path(tmp) / "start.py"), "--window", "install"])
                self.assertEqual(kwargs["cwd"], Path(tmp))
                self.assertEqual(kwargs["creationflags"], window.subprocess.CREATE_NEW_CONSOLE)
                self.assertTrue(kwargs["close_fds"])
                self.assertTrue({"shell", "stdin", "stdout", "stderr"}.isdisjoint(kwargs))
                (Path(tmp) / cmd[-1] / "ready").touch()
                return Mock()
            create.side_effect = simulated_child
            window.open_window("install")
            create.assert_called_once()
            self.assertFalse(list(Path(tmp).glob(".window-*")))

    @unittest.skipUnless(sys.platform == "win32", "requires Windows console API")
    def test_failure_to_launch_and_wrong_target(self):
        with TemporaryDirectory() as tmp, patch("window.ROOT", Path(tmp)), \
                patch("window.subprocess.Popen") as create:
            for target in ("s3", "unknown"):
                (Path(tmp) / "target.txt").write_text(target)
                with self.assertRaises(ValueError):
                    window.open_window("install")
            create.assert_not_called()
            create.return_value.poll.return_value = 1
            with self.assertRaises(ValueError):
                window.open_window("menu")
            self.assertFalse(list(Path(tmp).glob(".window-*")))

    @unittest.skipUnless(sys.platform == "win32", "requires Windows console API")
    def test_ready_only_when_interactive_and_valid(self):
        with TemporaryDirectory() as tmp, patch("pairing.ROOT", Path(tmp)), patch("start.main") as run, \
                patch("ctypes.windll.kernel32.SetConsoleTitleW"), patch("sys.stdin.isatty", return_value=True), \
                patch("sys.stdout.isatty", return_value=False) as visible:
            with self.assertRaises(board.Stop):
                start.window_main("install", ".window-test")
            visible.return_value = True
            with self.assertRaises(board.Stop):
                start.window_main("install", ".window-_/../other")
            run.assert_not_called()
            for mode in window.MODES:
                token = ".window-" + mode
                (Path(tmp) / token).mkdir()
                start.window_main(mode, token)
                self.assertTrue((Path(tmp) / token / "ready").is_file())
                run.assert_called_with(install=mode == "install", mode=mode)

    def test_daily_modes_cannot_flash(self):
        with patch("sys.stdin.isatty", return_value=True), patch("start.configure") as pair, \
                patch("lan.choose_host", return_value="192.168.1.8"), patch("start.launch") as chat, \
                patch("builtins.input", side_effect=AssertionError("no menu")), redirect_stdout(io.StringIO()):
            start.main(mode="wifi")
            pair.assert_called_once_with(False)
            start.main(mode="chat")
            chat.assert_called_once_with("wake", "192.168.1.8")
            pair.assert_called_once()

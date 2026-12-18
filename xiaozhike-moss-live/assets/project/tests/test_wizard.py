"""Exercise the installer with virtual USB, LAN, Wi-Fi and gateway only."""
import io
from contextlib import redirect_stdout
from types import SimpleNamespace
import struct
import unittest
from unittest.mock import patch, Mock

import board
import lan
import pairing
import start


def usb(name="COM8", identity="simulated", vid=0x303A):
    return SimpleNamespace(device=name, serial_number=identity, location=None, vid=vid, pid=0x1001)


HOST = "192.168.100.9"
WIFI = [" 测试 WiFi ", " example "]
TARGET = board.Target("COM8", ("serial", "simulated"))


class WizardTests(unittest.TestCase):
    def test_select_one_native_only_and_follow_renumber(self):
        with patch("serial.tools.list_ports.comports") as ports:
            for bad in [[], [usb(vid=0x1234)], [usb(), usb("COM9")], [usb(identity=None)]]:
                ports.return_value = bad
                with self.assertRaises(board.Stop):
                    board.device()
            ports.return_value = [usb(), usb("COM7", vid=0x1234)]
            start_device = board.device()
            self.assertEqual(start_device, TARGET)
            ports.return_value = [usb("COM19")]
            self.assertEqual(board.device(start_device).port, "COM19")
            ports.return_value = [usb(identity="different")]
            with self.assertRaises(board.Stop):
                board.device(start_device)
            self.assertNotIn("simulated", repr(start_device))

    def test_wait_for_same_board_and_both_features(self):
        with patch("pairing.time.sleep"), patch("serial.tools.list_ports.comports",
                side_effect=[[], [usb("COM4", "different")], [usb("COM12")], [usb("COM12")]]), \
                patch("serial.Serial") as serial, patch("pairing.secret", return_value=bytes(32)), \
                redirect_stdout(io.StringIO()):
            wire = serial.return_value.__enter__.return_value
            wire.readline.side_effect = [b"boot log\n", b"PAPERBOT-MOSS/1", b"PAPERBOT-PROFILE/paper",
                                         b"PAPERBOT-FOLLOW/1", b"late log\n", b"SAVED"]
            pairing.provision(TARGET, HOST, (b"test", b""), follow=True)
            serial.assert_called_once()
            self.assertEqual(serial.call_args.args[0], "COM12")
            requests = [x.args[0] for x in wire.write.call_args_list]
            self.assertEqual(requests[:3], [b"\nMOSS?\n", b"\nPROFILE?\n", b"\nFOLLOW?\n"])
            self.assertEqual(len(requests), 4)
            self.assertTrue(requests[-1].startswith(b"CFG1 "))
            serial.return_value.__exit__.assert_called_once()

    def test_network_auto_and_block_ambiguity(self):
        with patch("lan.routes") as routes, patch("lan.socket.socket") as sock:
            bind = sock.return_value.__enter__.return_value.bind
            routes.return_value = [(1, "127.0.0.1"), (1, "169.254.8.1"), (40, "10.0.0.9"), (3, HOST)]
            self.assertEqual(lan.choose_host(48732), HOST)
            bind.assert_called_once_with((HOST, 48732))
            for conflict in [[], [(1, "203.0.113.1")], [(2, "10.0.1.1"), (2, HOST)]]:
                routes.return_value = conflict
                with self.assertRaises(board.Stop):
                    lan.choose_host(48732)
            routes.return_value = [(3, HOST)]
            bind.side_effect = OSError()
            with self.assertRaises(board.Stop):
                lan.choose_host(48732)

    def test_two_inputs_only_including_restart_and_wake(self):
        from contextlib import ExitStack
        from unittest.mock import AsyncMock
        with ExitStack() as stack:
            def mock(name, **kwargs):
                return stack.enter_context(patch(name, **kwargs))
            out = stack.enter_context(redirect_stdout(io.StringIO()))
            mock("start.sys.stdin.isatty", return_value=True)
            mock("board.preflight")
            mock("board.device", return_value=TARGET)
            mock("lan.choose_host", return_value=HOST)
            mock("models.valid", return_value=True)
            mock("pairing.secret", return_value=bytes(32))
            mock("pairing.hidden", side_effect=AssertionError("unexpected hidden input"))
            mock("gateway.local_api_key", return_value="example")
            mock("voice.resolve")
            mock("wake.WakeRecognizer")
            run = mock("gateway.run", new_callable=AsyncMock)
            install = mock("board.install", return_value=TARGET)
            provision = mock("pairing.provision")
            answers = mock("builtins.input", side_effect=WIFI)
            start.main(install=True)
            self.assertEqual(answers.call_count, 2)
            self.assertTrue(all("Wi-Fi" in c.args[0] for c in answers.call_args_list))
            self.assertIn("明文", answers.call_args.args[0])
            install.assert_called_once_with(TARGET)
            provision.assert_called_once_with(TARGET, HOST, tuple(s.encode() for s in WIFI), follow=True)
            run.assert_awaited_once()
            self.assertEqual(run.call_args.args[0].mode, "wake")
            self.assertEqual(out.getvalue().count("整片擦除"), 1)
            self.assertNotIn(WIFI[1], out.getvalue())

    def test_plain_input_retry_and_cancel_before_flash(self):
        with patch("builtins.input", side_effect=["", "example1", "x", "short", *WIFI]), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(pairing.read_wifi(), tuple(x.encode() for x in WIFI))
        with patch("board.preflight"), patch("board.device", return_value=TARGET), \
                patch("lan.choose_host", return_value=HOST), patch("models.valid", return_value=True), \
                patch("builtins.input", side_effect=["test", KeyboardInterrupt]), \
                patch("board.install") as install, redirect_stdout(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                start.configure(True)
            install.assert_not_called()

    def test_pair_only_never_installs(self):
        with patch("start.sys.stdin.isatty", return_value=True), patch("board.install") as install, \
                patch("lan.choose_host", return_value=HOST), patch("board.device", return_value=TARGET), \
                patch("pairing.secret"), patch("pairing.provision") as provision, patch("start.launch"), \
                patch("builtins.input", side_effect=["1", *WIFI]), redirect_stdout(io.StringIO()):
            start.main()
            install.assert_not_called()
            provision.assert_called_once_with(TARGET, HOST, tuple(x.encode() for x in WIFI), follow=False)

    def test_config_payload_and_follow_guard(self):
        for valid in [False, True]:
            wire = Mock()
            wire.readline.side_effect = [b"PAPERBOT-MOSS/1", b"PAPERBOT-PROFILE/paper"] + (
                [b"PAPERBOT-FOLLOW/1", b"SAVED"] if valid else [b""] * 48)
            with patch("serial.Serial") as serial, patch("pairing.secret", return_value=bytes(32)), \
                    patch("pairing.time.sleep"), patch("board.device", return_value=TARGET), redirect_stdout(io.StringIO()):
                serial.return_value.__enter__.return_value = wire
                args = (TARGET, HOST, tuple(x.encode() for x in WIFI))
                if valid:
                    pairing.provision(*args, follow=True)
                    request = wire.write.call_args.args[0]
                    self.assertTrue(request.startswith(b"CFG1 "))
                    values = struct.unpack("<33s65s16s32s", bytes.fromhex(request[5:].decode()))
                    self.assertEqual([v.rstrip(b"\0").decode() for v in values[:3]], [*WIFI, HOST])
                else:
                    with self.assertRaises(ValueError):
                        pairing.provision(*args, follow=True)
                    self.assertFalse(any(c.args[0].startswith(b"CFG1") for c in wire.write.call_args_list))

    def test_real_handoff_never_reopens_after_follow(self):
        # Reproduce a device whose first open succeeds but whose next open
        # would fail immediately after the FOLLOW query.
        import serial
        from unittest.mock import MagicMock
        session = MagicMock()
        wire = session.__enter__.return_value
        wire.readline.side_effect = [b"PAPERBOT-MOSS/1", b"PAPERBOT-PROFILE/paper",
                                     b"PAPERBOT-FOLLOW/1", b"SAVED"]
        with patch("serial.Serial", side_effect=[session, serial.SerialException("reopened")]) as usb_open, \
                patch("pairing.time.sleep"), patch("pairing.secret", return_value=bytes(32)), \
                patch("board.preflight"), patch("board.install", return_value=TARGET) as install, \
                patch("board.device", return_value=TARGET), patch("lan.choose_host", return_value=HOST), \
                patch("models.valid", return_value=True), patch("builtins.input", side_effect=WIFI), \
                patch("start.launch") as chat, redirect_stdout(io.StringIO()):
            start.configure(True)
            install.assert_called_once()
            usb_open.assert_called_once()
            chat.assert_called_once_with("wake", HOST)
            self.assertTrue(wire.write.call_args.args[0].startswith(b"CFG1 "))

    def test_no_repeat_write_if_usb_drops_or_ack_lost(self):
        import serial
        for tail in ([b""]*8, [serial.SerialException("unplugged")]):
            with patch("pairing.time.sleep"), patch("board.device", return_value=TARGET), \
                    patch("pairing.secret", return_value=bytes(32)), patch("serial.Serial") as opener, \
                    patch("board.install") as flash, redirect_stdout(io.StringIO()):
                wire = opener.return_value.__enter__.return_value
                wire.readline.side_effect = [b"PAPERBOT-MOSS/1", b"PAPERBOT-PROFILE/paper"] + tail
                with self.assertRaisesRegex(ValueError, "无需刷机"):
                    pairing.provision(TARGET, HOST, (b"test", b""))
                opener.assert_called_once()
                flash.assert_not_called()
                self.assertEqual(sum(c.args[0].startswith(b"CFG1 ") for c in wire.write.call_args_list), 1)

    def test_swapped_usb_does_not_receive_wifi(self):
        with patch("pairing.time.sleep"), patch("serial.tools.list_ports.comports",
                side_effect=[[usb()]] + [[usb(identity="other")]]*7), \
                patch("pairing.secret", return_value=bytes(32)), patch("serial.Serial") as opener:
            wire = opener.return_value.__enter__.return_value
            wire.readline.side_effect = [b"PAPERBOT-MOSS/1", b"PAPERBOT-PROFILE/paper"]
            with self.assertRaisesRegex(ValueError, "未发送"):
                pairing.provision(TARGET, HOST, (b"test", b""))
            self.assertFalse(any(c.args[0].startswith(b"CFG1 ") for c in wire.write.call_args_list))

    def test_no_implicit_install_without_terminal(self):
        with patch("start.sys.stdin.isatty", return_value=False), patch("board.install") as install:
            with self.assertRaises(board.Stop):
                start.main(install=True)
            install.assert_not_called()

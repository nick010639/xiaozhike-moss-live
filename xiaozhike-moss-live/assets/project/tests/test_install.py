"""Exercise real esptool v4 write/verification logic against RAM, never open a serial port."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock
import zlib

from esptool.targets.esp32c3 import ESP32C3StubLoader
import board
import pairing
import port_s3


class RamChip(ESP32C3StubLoader):
    def __init__(self):
        self.secure_download_mode = False
        self.flash = bytearray([17]) * board.SIZE
        self.addresses = []
        self.erases = 0

    def erase_flash(self):
        assert not self.addresses
        self.erases += 1
        self.flash[:] = b"\xff" * board.SIZE

    def get_secure_boot_enabled(self):
        return False

    def get_flash_encryption_enabled(self):
        return False

    def get_encrypted_download_disabled(self):
        return False

    def get_chip_revision(self):
        return 4

    def get_minor_chip_version(self):
        return 4

    def flash_id(self):
        return 0x1640ef

    def flash_defl_begin(self, size, compressed, address):
        self.addresses.append(address)
        self.blocks = []
        return (compressed + self.FLASH_WRITE_SIZE - 1) // self.FLASH_WRITE_SIZE

    def flash_defl_block(self, block, seq, timeout):
        self.blocks.append(block)

    def flash_defl_finish(self, reboot, timeout):
        data = zlib.decompress(b"".join(self.blocks))
        offset = self.addresses[-1]
        self.flash[offset:offset+len(data)] = data

    def read_flash(self, offset, length):
        return bytes(self.flash[offset:offset+length])

    def flash_md5sum(self, address, size):
        return hashlib.md5(self.read_flash(address, size)).hexdigest()


class InstallerTests(unittest.TestCase):
    def test_reject_wrong_board_and_secure_boot(self):
        s3 = Mock(CHIP_NAME="ESP32-S3")
        with self.assertRaises(board.Stop):
            board.identify(s3)
        s3.run_stub.assert_not_called()
        c3 = RamChip()
        c3.get_secure_boot_enabled = lambda: True
        with self.assertRaises(board.Stop):
            board.identify(c3)

    def test_capacity_gate(self):
        chip = RamChip()
        chip.flash_id = lambda: 0x1740ef
        chip.run_stub = lambda: chip
        with patch("esptool.cmds.chip_id"), patch("esptool.cmds.flash_id"):
            with self.assertRaises(board.Stop):
                board.identify(chip)
        self.assertFalse(chip.addresses)

    def test_reject_invalid_image(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / board.FILES[0][1]
            image.parent.mkdir()
            image.write_bytes(b"no")
            with self.assertRaises(board.Stop):
                board.checked_images(root)

    @unittest.skipUnless((board.ROOT / "images/c3").is_dir(), "No C3 images in adaptation project")
    def test_real_esptool_in_memory(self):
        chip = RamChip()
        images = board.checked_images()
        with patch.object(chip, "read_flash", wraps=chip.read_flash) as reads:
            board.program(chip, images)
            self.assertTrue(all(c.args[1] < board.SIZE for c in reads.call_args_list))
        self.assertEqual(chip.erases, 1)
        self.assertEqual(chip.addresses, [0, 0x8000, 0x10000])
        expected = bytearray(b"\xff" * board.SIZE)
        for offset, _, data in images:
            expected[offset:offset+len(data)] = data
        self.assertEqual(chip.flash, expected)

    def test_wrong_profile_does_not_receive_wifi(self):
        port = Mock()
        port.readline.side_effect = [b"PAPERBOT-MOSS/1\n"] + [b"PAPERBOT-PROFILE/other\n"]*8
        target = board.Target("COM8", ("serial", "test-board"))
        with patch("serial.Serial") as serial, patch("pairing.hidden") as hidden, \
                patch("board.device", return_value=target), patch("pairing.secret", return_value=bytes(32)):
            serial.return_value.__enter__.return_value = port
            with self.assertRaises(ValueError):
                pairing.provision(target, "127.0.0.1", (b"test", b""))
            hidden.assert_not_called()
            self.assertTrue(all(x.args[0] in (b"\nMOSS?\n", b"\nPROFILE?\n") for x in port.write.call_args_list))

    @unittest.skipUnless((board.ROOT / "images/c3").is_dir(), "build C3 first")
    def test_install_from_detection_to_reboot_with_no_confirmation_input(self):
        from contextlib import redirect_stdout
        import io
        target = board.Target("COM8", ("serial", "test-board"))
        chip = RamChip()
        chip.run_stub = lambda: chip
        chip.flash_set_parameters = Mock()
        chip.hard_reset = Mock()
        chip._port = Mock()
        with patch("board.sys.stdin.isatty", return_value=True), patch("board.device", return_value=target), \
                patch("esptool.detect_chip", return_value=chip), patch("esptool.cmds.chip_id") as cid, \
                patch("esptool.cmds.flash_id") as fid, patch("serial.Serial") as serial, \
                patch("builtins.input", side_effect=AssertionError("unexpected input")), redirect_stdout(io.StringIO()):
            self.assertEqual(board.install(target), target)
        cid.assert_called_once()
        fid.assert_called_once()
        chip.flash_set_parameters.assert_called_once_with(board.SIZE)
        self.assertEqual(chip.erases, 1)
        chip.hard_reset.assert_called_once()
        chip._port.close.assert_called_once()
        serial.assert_not_called()

    def test_refuse_encryption_and_no_stub(self):
        for flag in ("secure_download_mode", "get_flash_encryption_enabled"):
            chip = RamChip()
            chip.run_stub = Mock()
            setattr(chip, flag, True if flag == "secure_download_mode" else lambda: True)
            with self.assertRaises(board.Stop):
                board.identify(chip)
            chip.run_stub.assert_not_called()
            self.assertEqual(chip.erases, 0)

    def test_s3_conflicts_and_new_project(self):
        data = dict(target="esp32s3", board="simulated", usb="serial-jtag", flash_mb=8,
                    mic="INMP441", amp="MAX98357A", display="SSD1306-128x64", mic_channel="left",
                    pins=dict(zip(port_s3.PINS, [4, 5, 6, 7, 8, 9])), reserved=[])
        for bad in [19, 20, 26, 35, 0, 5, "4", True]:
            with self.assertRaises(ValueError):
                port_s3.validate(dict(data, pins=dict(data["pins"], bclk=bad)))
        with self.assertRaises(ValueError):
            port_s3.validate(dict(data, reserved=[6]))
        with TemporaryDirectory() as tmp:
            import shutil
            root = Path(tmp)
            shutil.copytree(board.ROOT / "firmware", root / "firmware")
            dest = port_s3.create(data, root)
            self.assertIn("esp32s3", (dest / "CMakeLists.txt").read_text())
            self.assertFalse(any(dest.rglob("*.bin")))
            self.assertIn(".din=GPIO_NUM_6", (dest / "main/audio.c").read_text())
            with self.assertRaises(ValueError):
                port_s3.create(data, root)

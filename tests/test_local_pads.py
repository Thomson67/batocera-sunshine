"""Exercise the local-pad policy against a private sysfs tree, without root."""
from contextlib import ExitStack
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import local_pads as pads


XBOX = "Sunshine (libvirtualhid) X-Box Series Controller"
PHYS = "libvirtualhid/uhid/045e:028e/1"
REMOTE = "0005:045E:028E.000A"


class LocalPadsTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        for key in ("INPUT", "UHID", "VIRTUAL", "DRIVERS", "LOCK", "UDEV"):
            path = self.root / str(getattr(pads, key)).lstrip("/")
            (path.parent if key == "LOCK" else path).mkdir(parents=True, exist_ok=True)
            stack.enter_context(patch.object(pads, key, path))
        self.driver = pads.DRIVERS / "hid-generic"
        self.driver.mkdir()
        for attr in ("bind", "unbind"):
            (self.driver / attr).touch()
        self.writes = []
        self.count = 0
        self.policy = pads.Priority()
        stack.enter_context(patch.object(pads, "log"))
        stack.enter_context(patch.object(pads, "os", SimpleNamespace(**dict(vars(os), write=self.sysfs_write))))

    def sysfs_write(self, fd, data):
        # A successful unbind drops the input children, but not the UHID parent.
        path = Path(os.readlink(f"/proc/self/fd/{fd}"))
        self.assertIn(path, (self.driver / "bind", self.driver / "unbind"))
        hid = pads.UHID / data.decode("ascii")
        self.assertTrue(hid.is_dir())
        self.writes.append((path.name, data.decode("ascii")))
        if path.name == "unbind":
            (hid / "driver").unlink()
            (hid / "input").rename(hid / "hidden")
        else:
            (hid / "driver").symlink_to(self.driver)
            (hid / "hidden").rename(hid / "input")
        return len(data)

    def device(self, parent, name, bus="0003", key=0x130):
        self.count += 1
        link = pads.INPUT / f"input{self.count}"
        node = parent / "input" / link.name
        (node / "id").mkdir(parents=True)
        (node / "capabilities").mkdir()
        (node / "name").write_text(name + "\n")
        (node / "id/bustype").write_text(bus + "\n")
        words = [f"{1 << (key % 64):x}"] + ["0"] * (key // 64)
        (node / "capabilities/key").write_text(" ".join(words) + "\n")
        (node / f"event{self.count}").mkdir()
        (node / f"js{self.count}").mkdir()
        link.symlink_to(node)
        return link

    def uhid(self, ident=REMOTE, name=XBOX, phys=PHYS, key=0x130):
        hid = pads.UHID / ident
        hid.mkdir()
        (hid / "uevent").write_text(f"HID_NAME={name}\nHID_PHYS={phys}\n")
        (hid / "driver").symlink_to(self.driver)
        self.device(hid, name, "0005", key)
        return hid

    def tick(self, n=1):
        for _ in range(n):
            self.policy.step()

    def test_xpadneo_series_and_8bitdo_receiver(self):
        self.driver = self.driver.rename(pads.DRIVERS / "xpadneo")
        ident = "0005:045E:0B13.0015"
        hid = self.uhid(ident, phys="libvirtualhid/uhid/045e:0b13/5")
        self.device(hid, XBOX + " Consumer Control", "0005", key=0xe2)
        self.device(hid, XBOX + " Keyboard", "0005", key=0x1e)
        local = "8BitDo Ultimate 2C Wireless Controller"
        self.device(self.root / "usb/3-1.3:1.1", local + " Keyboard", key=0x1e)
        self.assertEqual(pads.scan()[0], [])
        pad = self.device(self.root / "usb/3-1.3:1.0", local)
        self.assertEqual(pads.scan()[0], [local])
        self.tick(3)
        self.assertEqual(self.writes, [("unbind", ident)])
        self.assertEqual(pads.scan()[0], [local])
        pad.unlink()
        self.tick(3)
        self.assertEqual(self.writes, [("unbind", ident), ("bind", ident)])
        self.assertEqual(len(pads.scan()[1]), 1)
        pads.log.assert_not_called()

    def test_explicit_udev_joystick_type_wins_over_key_bitmap(self):
        self.uhid()
        keyboard = self.device(self.root / "usb/keyboard", "Combo keyboard")
        controller = self.device(self.root / "usb/pad", "Arcade", key=0x100)
        for entry, number, value in [(keyboard, "13:83", 0), (controller, "13:82", 1)]:
            (next(entry.glob("event*")) / "dev").write_text(number)
            (pads.UDEV / ("c" + number)).write_text(f"E:ID_INPUT_JOYSTICK={value}\n")
        self.assertEqual(pads.scan()[0], ["Arcade"])
        self.tick(2)
        controller.unlink()
        self.tick(3)
        self.assertEqual(self.writes, [("unbind", REMOTE), ("bind", REMOTE)])

    def test_hotplug_waits_for_last_local_pad(self):
        self.uhid()
        self.tick(4)
        usb = self.device(self.root / "usb", "8BitDo")
        self.tick()
        self.assertEqual(self.writes, [])
        self.tick()
        bt = self.uhid("0005:054C:0CE6.000F", "Wireless Controller", "aa:bb:cc:dd:ee:ff")
        self.assertEqual(pads.scan()[0], ["8BitDo", "Wireless Controller"])
        usb.unlink()
        self.tick(4)
        bt.rename(self.root / "disconnected")
        self.tick(2)
        self.assertEqual(self.writes, [("unbind", REMOTE)])
        self.tick(3)
        self.assertEqual(self.writes, [("unbind", REMOTE), ("bind", REMOTE)])
        self.assertEqual(len(pads.scan()[1]), 1)

    def test_local_first_multiple_remotes_stream_recreated(self):
        self.device(self.root / "usb", "Arcade joystick", key=0x120)
        self.tick(2)
        first = self.uhid()
        other = "0005:045E:028E.000B"
        self.uhid(other, phys=PHYS[:-1] + "2")
        self.tick(3)
        self.assertCountEqual(self.writes, [("unbind", REMOTE), ("unbind", other)])
        first.rename(self.root / "gone")
        new = "0005:045E:028E.000D"
        self.uhid(new)
        self.tick(2)
        self.assertEqual(self.writes[2:], [("unbind", new)])
        self.policy.restore()
        self.assertCountEqual(self.writes[3:], [("bind", other), ("bind", new)])

    def test_ignore_mouse_motion_evmapy_and_unidentified_controllers(self):
        self.uhid()
        self.device(pads.VIRTUAL, "evmapy")
        self.device(self.root / "usb", "libvirtualhid Mouse (Absolute)", key=0x110)
        self.device(self.root / "usb", "Wireless Controller Motion Sensors", key=0)
        self.device(self.root / "usb", "Wireless Controller Touchpad", key=0x14a)
        self.device(pads.VIRTUAL, "Sunshine (libvirtualhid) Xbox 360")
        self.uhid("0005:054C:0CE6.000F", "Wireless Controller", "libvirtualhid/uhid/054c:0ce6/3")
        self.uhid("0005:045E:028E.000C", XBOX, "aa:bb:cc:dd:ee:ff")
        self.uhid("0005:045E:028E.000D", "Other (libvirtualhid) gamepad", "")
        self.tick(5)
        self.assertEqual(pads.scan()[0], [])
        self.assertEqual(self.writes, [])
        self.device(self.root / "usb", "8BitDo")
        self.tick(3)
        self.assertEqual(self.writes, [("unbind", REMOTE)])

    def test_revalidate_identity_before_detach_and_before_restore(self):
        hid = self.uhid()
        pad, = pads.scan()[1]
        (hid / "uevent").write_text("HID_NAME=Wireless Controller\nHID_PHYS=bluetooth\n")
        self.assertFalse(pad.change(True))
        self.assertEqual(self.writes, [])
        (hid / "uevent").write_text(f"HID_NAME={XBOX}\nHID_PHYS={PHYS}\n")
        self.device(self.root / "usb", "Local")
        self.tick(2)
        hid.rename(self.root / "previous")
        replacement = self.uhid()
        (replacement / "driver").unlink()
        self.policy.restore()
        self.assertEqual(self.writes, [("unbind", REMOTE)])

    def test_reject_driver_outside_hid_bus_and_fake_ids(self):
        hid = self.uhid()
        (hid / "driver").unlink()
        (hid / "driver").symlink_to(self.root)
        self.uhid("not-an-id")
        self.assertFalse(pads.scan()[1])

    def test_detach_requires_restore_path(self):
        self.device(self.root / "usb", "Local")
        self.uhid()
        (self.driver / "bind").unlink()
        self.tick(4)
        self.assertEqual(self.writes, [])
        self.assertFalse(self.policy.held)

    def test_refuse_symlinked_restore_path(self):
        self.device(self.root / "usb", "Local")
        self.uhid()
        (self.driver / "bind").unlink()
        (self.driver / "bind").symlink_to(self.driver / "unbind")
        self.tick(3)
        self.assertEqual(self.writes, [])

    def test_failed_unbind_never_follows_symlink(self):
        self.device(self.root / "usb", "Local")
        self.uhid()
        target = self.driver / "unbind"
        target.unlink()
        target.symlink_to(self.driver / "bind")
        self.tick(3)
        self.assertFalse(self.policy.held)
        self.assertEqual(self.writes, [])

    def test_restore_failure_is_retried(self):
        self.device(self.root / "usb", "Local")
        self.uhid()
        self.tick(2)
        with patch.object(pads.os, "write", side_effect=PermissionError()):
            self.policy.restore()
        self.assertEqual(len(self.policy.held), 1)
        self.policy.restore()
        self.assertEqual(self.writes, [("unbind", REMOTE), ("bind", REMOTE)])
        self.assertFalse(self.policy.held)

    def test_driver_error_reported_once_and_retry_does_not_delay_other_pad(self):
        usb = self.device(self.root / "usb", "Local")
        self.uhid()
        self.tick(2)
        usb.unlink()
        with patch.object(pads.time, "monotonic", return_value=10) as clock:
            with patch.object(pads.os, "write", side_effect=PermissionError()):
                self.tick(3)
                clock.return_value = 16
                self.tick()
            pads.log.assert_called_once()
            other = "0005:045E:028E.000B"
            self.uhid(other, phys=PHYS[:-1] + "2")
            second = self.device(self.root / "usb", "Second pad")
            self.tick(2)
            second.unlink()
            self.tick(3)
            self.assertEqual(self.writes[-1], ("bind", other))
            self.assertEqual(len(self.policy.held), 1)
            clock.return_value = 22
            self.tick()
        self.assertEqual(self.writes[-1], ("bind", REMOTE))
        self.assertFalse(self.policy.held)

    def test_repeated_activation_is_quiet_and_status_remains_available(self):
        self.device(self.root / "usb", "Local")
        with pads.LOCK.open("w") as lock:
            pads.fcntl.flock(lock, pads.fcntl.LOCK_EX)
            print(1, file=lock, flush=True)
            with patch.object(pads.signal, "signal"):
                pads.watch(lambda: True)
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                pads.status()
        self.assertIn("Locales USB/Bluetooth · Local", out.getvalue())
        self.assertIn("Surveillance active · manettes suspendues 1", out.getvalue())
        self.assertFalse(self.writes)
        pads.log.assert_not_called()

    def test_watcher_stops_with_bluetooth_pad_still_connected(self):
        self.uhid("0005:054C:0CE6.000F", "Wireless Controller", "aa:bb:cc:dd:ee:ff")
        self.uhid()
        active = iter([True, True, True, False])
        with patch.object(pads.signal, "signal"), patch.object(pads.time, "sleep"):
            pads.watch(lambda: next(active))
        self.assertEqual(self.writes, [("unbind", REMOTE), ("bind", REMOTE)])


if __name__ == "__main__":
    unittest.main()

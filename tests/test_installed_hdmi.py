"""Check HDMI opt-in and boot behavior with no access to the host GPU."""
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import manager
import test_install


HELPER = r'''
import json
import os
from pathlib import Path
import sys

root = Path(os.environ["FIXTURE"])
profile = root / "system/sunshine-test/hdmi-profile.json"
active = root / "run/sunshine-hdmi/active.json"
action = sys.argv[1]
with (root / "hdmi.calls").open("a") as log:
    print(action, file=log)
if action == "save":
    profile.write_text(json.dumps(dict(digest="a" * 64, bdf="0000:03:00.0", connector="HDMI-A-1")))
elif action == "restore":
    if (root / "refuse-restore").exists():
        sys.exit("Simulated HDMI failure")
    active.parent.mkdir(exist_ok=True)
    active.write_bytes(profile.read_bytes())
elif action == "disable":
    active.unlink(missing_ok=True)
    profile.unlink(missing_ok=True)
else:
    sys.exit("Unexpected command " + action)
'''


class InstalledHDMITest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        (f.src / "tools/hdmi_test.py").write_text(HELPER)
        f.snapshot()
        self.calls = f.root / "hdmi.calls"
        self.profile = f.base / "hdmi-profile.json"
        self.active = f.root / "run/sunshine-hdmi/active.json"

    def set_x11(self):
        f = self.fixture
        f.xorg_no_monitor()
        for name in ("getLocalXDisplay", "xrandr"):
            path = f.root / "bin" / name
            path.write_text(path.read_text().replace(":2", ":0"))
        (f.root / "full-hd").touch()

    def install(self, xorg=True):
        f = self.fixture
        if xorg:
            self.set_x11()
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.profile.exists())
        return f

    def test_test_branch_adopts_active_session_without_reset(self):
        f = self.fixture
        self.set_x11()
        self.active.parent.mkdir()
        self.active.write_text('{"digest":"' + 'a' * 64 + '"}')
        with tarfile.open(f.root / "main.tar.gz", "w:gz") as archive:
            archive.add(f.src, arcname="batocera-sunshine-test-xorg-games")
        f.run_cmd(f.src / "install.sh", "--test-xorg", "--xorg-hdmi")
        f.wait_launch(1)
        self.assertIn("EDID appliqué", f.run_cmd(f.service, "status"))
        self.assertEqual(self.calls.read_text().splitlines(), ["save"])
        self.assertFalse((f.root / "boot/postshare.sh").exists())
        f.run_cmd(f.service, "uninstall")
        self.assertFalse(self.active.exists())
        self.assertFalse(self.profile.exists())

    def test_old_six_file_installer_uses_same_archive(self):
        f = self.fixture
        self.set_x11()
        # A pre-4.1.5 update downloads main.tar.gz and extracts just these files.
        original = (f.src / "install.sh").read_text()
        legacy = f.root / "old-install.sh"
        legacy.write_text(original.replace(',\n         "tools/hdmi_test.py")', ')'))
        self.assertNotEqual(original, legacy.read_text())
        f.run_cmd(legacy)
        f.wait_launch(1)
        self.assertEqual((f.current / "tools/hdmi_test.py").read_text(), HELPER)
        self.assertFalse(self.profile.exists())

    def test_explicit_opt_in_and_disable_survive_restarts(self):
        f = self.install()
        f.run_cmd(f.service, "hdmi", "on")
        self.assertEqual(self.calls.read_text().splitlines(), ["save", "restore"])
        self.assertEqual(self.active.read_bytes(), self.profile.read_bytes())
        self.active.unlink()  # /run was cleared at reboot
        f.run_cmd(f.service, "restart")
        f.wait_launch(2)
        self.assertEqual(self.active.read_bytes(), self.profile.read_bytes())
        self.assertIn("EDID appliqué", f.run_cmd(f.service, "status"))
        f.run_cmd(f.service, "hdmi", "off")
        self.assertFalse(self.active.exists())
        self.assertFalse(self.profile.exists())
        f.run_cmd(f.service, "restart")
        f.wait_launch(3)
        self.assertEqual(self.calls.read_text().splitlines(), ["save", "restore", "restore", "disable"])

    def test_failed_restore_still_starts_sunshine(self):
        f = self.install()
        f.run_cmd(f.service, "hdmi", "on")
        self.active.unlink()
        (f.root / "refuse-restore").touch()
        f.run_cmd(f.service, "restart")
        f.wait_launch(2)
        self.assertEqual(self.calls.read_text().splitlines(), ["save", "restore", "restore"])
        self.assertTrue(self.profile.exists())
        self.assertFalse(self.active.exists())
        status = f.run_cmd(f.service, "status")
        self.assertNotIn("PID inactif", status)
        self.assertIn("EDID non appliqué", status)

    def test_wayland_refuses_opt_in_without_calling_helper(self):
        f = self.install(xorg=False)
        self.assertIn("Xorg", f.run_cmd(f.service, "hdmi", "on", fail=True))
        self.assertIn("Xorg", f.run_cmd(f.src / "install.sh", "--xorg-hdmi", fail=True))
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.profile.exists())


class HDMIWaitTest(unittest.TestCase):
    def test_wait_for_disconnect_then_return_to_menu(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        profile = root / "profile"
        profile.touch()
        status = root / "card0-HDMI-A-1/status"
        status.parent.mkdir()
        status.write_text("connected")
        self.enterContext(patch.multiple(manager, HDMI_PROFILE=profile, HDMI_STATE=root / "state"))
        self.enterContext(patch.object(manager, "Path", return_value=root))
        check = self.enterContext(patch.object(manager, "game_running", side_effect=[True, False]))
        restore = self.enterContext(patch.object(manager, "hdmi_call"))
        def wait(seconds):
            if seconds == 3:
                status.write_text("disconnected")
        with patch.object(manager.time, "sleep", side_effect=wait):
            manager.hdmi_watch(os.getppid())
        self.assertEqual(check.call_count, 2)
        restore.assert_called_once_with("restore", os.environ)

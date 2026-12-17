"""Upgrade, opt-out and hardware isolation in installed services."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import manager
import test_install


class InstalledHDMITest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.marker = f.base / "hdmi-auto.off"
        helper = f.src / "tools/headless_x11.py"
        helper.write_text('''
import os
from pathlib import Path
import sys
root = Path(os.environ["FIXTURE"])
with (root / "helper.calls").open("a") as log:
    print(sys.argv[1], file=log)
sys.exit("Simulated unavailable driver")
''')
        self.helper = helper
        self.calls = f.root / "helper.calls"
        f.snapshot()

    def xorg(self):
        f = self.fixture
        f.xorg_no_monitor()
        port = f.root / "sys/class/drm/card0-HDMI-A-1"
        port.mkdir(parents=True)
        (port / "status").write_text("disconnected")
        (port / "enabled").write_text("disabled")
        (f.root / "full-hd").touch()
        return f

    def test_old_six_file_installer_uses_same_archive(self):
        f = self.xorg()
        original = (f.src / "install.sh").read_text()
        legacy = f.root / "old-install.sh"
        legacy.write_text(original.split(',\n         "tools/headless_x11.py"', 1)[0]
                          + ')\nargs = ' + original.split('\nargs = ', 1)[1])
        self.assertNotEqual(original, legacy.read_text())
        f.run_cmd(legacy)
        f.wait_launch(1)
        for name in manager.TOOLS:
            self.assertEqual((f.current / name).read_bytes(), (f.src / name).read_bytes())
        self.assertEqual(self.calls.read_text(), "auto\n")
        self.assertFalse((f.root / "boot/postshare.sh").exists())

    def test_missing_tool_aborts_before_activation(self):
        f = self.xorg()
        (f.src / "tools/fallback_edid.py").unlink()
        f.snapshot()
        f.run_cmd(f.src / "install.sh", fail=True)
        self.assertFalse(f.service.exists())

    def test_unavailable_driver_and_persistent_opt_out(self):
        f = self.xorg()
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertEqual(self.calls.read_text(), "auto\n")
        self.assertNotIn("PID inactif", f.run_cmd(f.service, "status"))
        f.run_cmd(f.service, "hdmi", "off")
        self.assertTrue(self.marker.is_file())
        f.run_cmd(f.service, "restart")
        f.wait_launch(2)
        self.assertEqual(self.calls.read_text(), "auto\n")
        self.assertIn("Désactivé", f.run_cmd(f.service, "status"))
        f.run_cmd(f.service, "hdmi", "on", fail=True)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.calls.read_text(), "auto\nauto\n")

    def test_wayland_never_invokes_xorg_helper_or_requires_amd(self):
        f = self.fixture
        (f.root / "dev/dri/radeonsi_drv_video.so").unlink()
        f.command("vainfo", "exit 1")
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertIn("Xorg", f.run_cmd(f.service, "hdmi", "on", fail=True))
        self.assertFalse(self.calls.exists())
        self.assertNotIn("encoder =", (f.base / "sunshine.conf").read_text())

    def test_xorg_ready_before_es(self):
        f = self.xorg()
        f.command("pgrep", '[[ "$*" == "-x Xorg|X" ]]')
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertEqual(self.calls.read_text(), "auto\n")


class HDMIWaitTest(unittest.TestCase):
    def test_defer_until_game_exits(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        status = root / "card0-HDMI-A-1/status"
        status.parent.mkdir()
        status.write_text("connected")
        (status.parent / "enabled").write_text("enabled")
        state = root / "state"
        self.enterContext(patch.multiple(manager, DRM=root, HDMI_STATE=state, HDMI_OFF=root / "off", BASE=root))
        before = manager.drm_snapshot()
        status.write_text("disconnected")
        check = self.enterContext(patch.object(manager, "game_running", side_effect=[True, False]))
        restore = self.enterContext(patch.object(manager, "hdmi_call", side_effect=lambda *a: state.touch()))
        env = {"DISPLAY": ":2"}
        with patch.object(manager.time, "sleep"), patch.object(manager.os, "getppid",
                                                              side_effect=lambda: 1 if state.exists() else 2):
            manager.hdmi_watch(2, before, env)
        self.assertEqual(check.call_count, 2)
        restore.assert_called_once_with("auto", env)

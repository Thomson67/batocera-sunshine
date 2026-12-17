"""Simulate both service profiles and a running AppImage in a temporary tree."""
import tarfile
import time
import unittest

import test_install


class InstalledPadsTest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.marker = f.base / "pads-local.on"

    def wait_monitor(self, expected=True):
        f = self.fixture
        for _ in range(24):
            output = f.run_cmd(f.service, "pads", "status")
            if ("Surveillance active" in output) == expected:
                return
            time.sleep(.1)
        self.fail(f.log.read_text()[-1400:])

    def test_hot_switches_preserve_live_service(self):
        f = self.fixture
        f.xorg()
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.wait_monitor(False)
        self.assertFalse(self.marker.exists())
        pid = f.root / "run/batocera-sunshine.pid"
        before = pid.read_bytes()
        config = f.base / "sunshine-x11.conf"
        original = config.read_bytes()
        f.run_cmd(f.service, "pads", "on")
        self.wait_monitor()
        f.run_cmd(f.service, "pads", "off")
        self.wait_monitor(False)
        self.assertEqual(pid.read_bytes(), before)
        self.assertEqual(original, config.read_bytes())
        self.assertFalse(self.marker.exists())
        self.assertEqual(f.log.read_text().count("Launching Sunshine"), 1)

    def test_test_branch_and_return_to_stable(self):
        f = self.fixture
        f.xorg()
        with tarfile.open(f.root / "main.tar.gz", "w:gz") as archive:
            archive.add(f.src, arcname="batocera-sunshine-test-local-pads")
        f.run_cmd(f.src / "install.sh", "--test-pads", "--no-auto")
        f.wait_launch(1)
        self.assertEqual((f.src / "tools/local_pads.py").read_bytes(),
                         (f.current / "tools/local_pads.py").read_bytes())
        self.assertIn("Auto off", f.run_cmd(f.service, "status"))
        f.snapshot()
        f.run_cmd(f.service, "check")

    def test_opt_in_persists_across_wayland_restart(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        f.run_cmd(f.service, "pads", "on")
        self.wait_monitor()
        f.run_cmd(f.service, "restart")
        f.wait_launch(2)
        time.sleep(1)
        self.wait_monitor()
        self.assertTrue(self.marker.exists())
        f.run_cmd(f.service, "stop")
        self.wait_monitor(False)
        f.run_cmd(f.service, "pads", "off")
        self.assertFalse(self.marker.exists())

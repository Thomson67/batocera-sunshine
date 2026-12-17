"""Simulate both service profiles and a running AppImage in a temporary tree."""
import json
import time
import unittest

import manager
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

    def test_upgrade_from_preview_preserves_opt_in_and_pairing(self):
        f = self.fixture
        f.xorg()
        f.run_cmd(f.src / "install.sh", "--no-auto")
        f.wait_launch(1)
        f.run_cmd(f.service, "pads", "on")
        self.wait_monitor()
        # 4.2.0 and its preview both fetch only the original nine files on update.
        installer = f.current / "install.sh"
        original = installer.read_text()
        installer.write_text(original.replace(', "tools/local_pads.py"', ''))
        self.assertNotEqual(original, installer.read_text())
        meta = f.current / "version.json"
        meta.write_text(json.dumps(dict(json.loads(meta.read_text()), integration="4.2.0")))
        pairing = f.home / ".config/sunshine/sunshine_state.json"
        pairing.parent.mkdir(exist_ok=True)
        pairing.write_bytes(b"fixture")
        f.run_cmd(f.service, "update")
        f.wait_launch(2)
        self.wait_monitor()
        self.assertEqual(pairing.read_bytes(), b"fixture")
        self.assertEqual(json.loads(meta.read_text())["integration"], manager.VERSION)
        self.assertEqual((f.src / "tools/local_pads.py").read_bytes(),
                         (f.current / "tools/local_pads.py").read_bytes())
        self.assertIn("Auto off", f.run_cmd(f.service, "status"))
        f.run_cmd(f.service, "auto", "on")
        self.assertIn("Auto on", f.run_cmd(f.service, "status"))
        self.assertIn("Déjà à jour", f.run_cmd(f.service, "check"))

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

"""Xorg capture with an extra Xwayland socket and a disposable service install."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_install
from tools import x11_screenshot as shot


# A minimal Batocera-compatible script: both SSH and hotkeys run this file.
SCRIPT = br"""#!/bin/sh

export DISPLAY=$(getLocalXDisplay)
# x11grab
printf '%s\n' "$DISPLAY" "$XAUTHORITY" "$@"
"""


class SelectorTest(unittest.TestCase):
    def test_only_exact_xorg_selector(self):
        for script in (SCRIPT.replace(b"x11grab", b"grim"), SCRIPT + shot.SELECTOR,
                       SCRIPT.replace(shot.SELECTOR, b"export DISPLAY=:5\n"),
                       SCRIPT.replace(b"#!/bin/sh", b"#!/usr/bin/python3"), b"\\0" + SCRIPT):
            with self.subTest(script=script):
                self.assertIsNone(shot.render(script, {"DISPLAY": ":0"}))
        for display in ("localhost:10.0", "127.0.0.1:0", "", ":0; false", ":1\n"):
            self.assertIsNone(shot.render(SCRIPT, {"DISPLAY": display}))
        self.assertEqual(shot.render(SCRIPT, {"DISPLAY": ":7.0"}),
                         SCRIPT.replace(shot.SELECTOR, shot.MARK + b":7.0\nexport DISPLAY=:7.0\n"))

    def test_reject_foreign_mount_symlink_and_insecure_source(self):
        with tempfile.TemporaryDirectory() as work, patch.object(shot, "command") as run:
            root = Path(work)
            tmp = root / "private"
            tmp.mkdir(mode=0o700)
            target = root / "batocera-screenshot"
            target.write_bytes(SCRIPT)
            target.chmod(0o755)
            mounts = root / "mounts"
            with patch.object(shot, "TARGET", target), patch.object(shot, "MOUNTS", mounts):
                mounts.write_text(f"99 20 1:1 / {target} ro - ext4 root ro\n")
                other = tmp / target.name
                other.write_bytes(b"not the mounted file")
                shot.configure(tmp, {"DISPLAY": ":0"})
                shot.configure(tmp)
                self.assertEqual(other.read_bytes(), b"not the mounted file")
                other.unlink()
                mounts.write_text("")
                other.symlink_to(target)
                shot.configure(tmp, {"DISPLAY": ":0"})
                self.assertTrue(other.is_symlink())
                other.unlink()
                tmp.chmod(0o755)
                shot.configure(tmp, {"DISPLAY": ":0"})
                self.assertEqual(target.read_bytes(), SCRIPT)
                run.assert_not_called()


class ScreenshotServiceTest(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_install.InstallTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.target = f.root / "bin/batocera-screenshot"
        self.copy = f.root / "run/batocera-sunshine" / self.target.name
        self.target.write_bytes(SCRIPT)
        self.target.chmod(0o755)
        self.mounts = f.root / "mounts"
        self.mounts.touch()
        helper = f.src / "tools/x11_screenshot.py"
        helper.write_text(helper.read_text().replace("/proc/self/mountinfo", str(self.mounts)))
        # Simulate the mount with a hard link. No host files or real mounts.
        f.command("mount", r'''
[[ $1 == --bind && $2 == "$FIXTURE/run/batocera-sunshine/batocera-screenshot" ]]
[[ $3 == "$FIXTURE/bin/batocera-screenshot" && ! -e "$FIXTURE/original" ]]
mv "$3" "$FIXTURE/original"
ln "$2" "$3"
echo "47 30 1:2 / $3 rw - tmpfs tmpfs rw" > "$FIXTURE/mounts"
''')
        f.command("umount", r'''
[[ $1 == "$FIXTURE/bin/batocera-screenshot" && -e "$FIXTURE/original" ]]
mv "$FIXTURE/original" "$1"
: > "$FIXTURE/mounts"
''')
        f.snapshot()

    def test_capture_by_existing_command_restores_on_restart_and_uninstall(self):
        f = self.fixture
        f.xorg()
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertIn("Captures Batocera | Xorg :2", f.run_cmd(f.service, "status"))
        # A stale or active Xwayland appears after starting Sunshine.
        f.command("getLocalXDisplay", "echo :1")
        self.assertEqual(f.run_cmd(self.target, "--all", "/path with spaces.png").splitlines(),
                         [":2", str(f.root / "Xauthority"), "--all", "/path with spaces.png"])
        self.assertTrue(self.target.samefile(self.copy))
        f.run_cmd(f.service, "stop")
        self.assertFalse(self.copy.exists())
        self.assertEqual(self.target.read_bytes(), SCRIPT)
        self.assertEqual(f.run_cmd(self.target).splitlines()[0], ":1")
        f.command("getLocalXDisplay", "echo :2")
        f.run_cmd(f.service, "start")
        f.wait_launch(2)
        f.run_cmd(f.service, "restart")
        f.wait_launch(3)
        f.run_cmd(f.service, "uninstall")
        self.assertEqual(self.target.read_bytes(), SCRIPT)
        self.assertFalse(self.copy.exists())

    def test_opt_out_and_failed_bind_leave_original_and_start_stream(self):
        f = self.fixture
        f.xorg()
        marker = f.base / "x11-screenshot.off"
        marker.touch()
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertEqual(self.target.read_bytes(), SCRIPT)
        marker.unlink()
        f.command("mount", 'touch "$FIXTURE/denied"; exit 1')
        f.run_cmd(f.service, "restart")
        f.wait_launch(2)
        self.assertTrue((f.root / "denied").exists())
        self.assertFalse(self.copy.exists())
        self.assertEqual(self.target.read_bytes(), SCRIPT)
        self.assertIn("Sélection native", f.run_cmd(f.service, "status"))

    def test_wayland_never_binds(self):
        f = self.fixture
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        self.assertFalse(self.copy.exists())
        self.assertEqual(self.target.read_bytes(), SCRIPT)

    def test_closed_status_pipe_and_busy_mount(self):
        f = self.fixture
        f.xorg()
        f.run_cmd(f.src / "install.sh")
        f.wait_launch(1)
        read, write = os.pipe()
        os.close(read)
        with os.fdopen(write, "wb") as stream:
            result = subprocess.run(["bash", f.service, "status"], env=f.env, stdout=stream,
                                    stderr=subprocess.PIPE, timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn(b"Broken pipe", result.stderr)
        f.command("umount", r'''
[[ $1 == -l && $2 == "$FIXTURE/bin/batocera-screenshot" ]] || exit 32
mv "$FIXTURE/original" "$2"
: > "$FIXTURE/mounts"
''')
        f.run_cmd(f.service, "stop")
        self.assertFalse(self.copy.exists())
        self.assertEqual(self.target.read_bytes(), SCRIPT)

    def test_upgrade_via_previous_installer(self):
        f = self.fixture
        f.xorg()
        f.run_cmd(f.src / "install.sh", "--no-auto")
        f.wait_launch(1)
        entry = f.current / "install.sh"
        old = entry.read_text().replace(',\n         "tools/x11_screenshot.py"', '')
        self.assertNotIn("x11_screenshot", old)
        entry.write_text(old)
        f.run_cmd(f.service, "update")
        f.wait_launch(2)
        self.assertTrue(self.target.samefile(self.copy))
        self.assertTrue((f.current / "tools/x11_screenshot.py").is_file())
        self.assertIn("Auto off", f.run_cmd(f.service, "status"))

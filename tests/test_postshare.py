"""Verify preservation of Batocera boot files and mount flags without a real mount."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch

import manager


class PostshareTest(unittest.TestCase):
    def test_round_trip_including_initially_empty_file(self):
        for original in (None, b"", b"#!/bin/bash\n", b"#!/bin/sh\nexit 0",
                         b"echo start\nexit 0\n", b"#!/bin/bash\nset -eu\n# \xc3\xa9cran\n"):
            with self.subTest(original=original):
                result = manager.edit_postshare(original, True)
                self.assertEqual(result, manager.edit_postshare(result, True))
                self.assertEqual(manager.edit_postshare(result, False), original)
                subprocess.run(["bash", "-n"], input=result, check=True)
        subprocess.run(["sh", "-n"], input=manager.XORG_RC, check=True)

    def test_keep_edits_outside_the_block(self):
        base = b"#!/bin/bash\necho original\n"
        edited = manager.edit_postshare(base, True) + b"echo added\n"
        self.assertEqual(manager.edit_postshare(edited, False), base + b"echo added\n")
        for script in (edited.replace(b" 60\n", b" 120\n"), edited + manager.XORG_HOOK,
                       manager.HOOK_START, manager.HOOK_END):
            for enabled in (True, False):
                with self.assertRaises(RuntimeError):
                    manager.edit_postshare(script, enabled)

    def test_refuse_nonstandard_scripts(self):
        for script in (b"#!/bin/bash\r\n", b"#!/bin/sh\n\x00", b"echo -fakescreenfps 30",
                       b"cp myfile /etc/X11/xinit/xserverrc"):
            with self.assertRaises(RuntimeError):
                manager.edit_postshare(script, True)
            self.assertEqual(manager.edit_postshare(script, False), script)
        with tempfile.TemporaryDirectory() as work, patch.object(manager, "BOOT", Path(work)):
            path = manager.BOOT / "postshare.sh"
            path.symlink_to("missing")
            with self.assertRaises(RuntimeError):
                manager.postshare_change(True)
            self.assertTrue(path.is_symlink())

    def test_read_only_restored_on_success_and_error(self):
        for fail in (True, False):
            with self.subTest(fail=fail), patch.object(os.path, "ismount", return_value=True), \
                    patch.object(os, "statvfs") as stat, patch.object(subprocess, "run") as run:
                stat.return_value.f_flag = os.ST_RDONLY
                try:
                    with manager.writable_boot():
                        if fail:
                            raise OSError("no space")
                except OSError:
                    self.assertTrue(fail)
                self.assertEqual(run.call_args_list, [
                    call(["mount", "-o", "remount,rw", manager.BOOT], check=True),
                    call(["mount", "-o", "remount,ro", manager.BOOT], check=True)])

    def test_no_remount_for_writable_or_missing_boot_partition(self):
        with patch.object(os.path, "ismount") as mounted, patch.object(os, "statvfs") as stat, \
                patch.object(subprocess, "run") as run:
            mounted.return_value = True
            stat.return_value.f_flag = 0
            with manager.writable_boot():
                pass
            mounted.return_value = False
            with self.assertRaises(RuntimeError), manager.writable_boot():
                self.fail("unmounted /boot")
            run.assert_not_called()

    def test_wayland_cannot_opt_in(self):
        with patch.object(manager, "detect_backend", return_value="wlr"):
            with self.assertRaisesRegex(RuntimeError, "Xorg native"):
                manager.check_xorg_60()

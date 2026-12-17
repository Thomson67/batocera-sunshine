"""Native Xorg display selection and one-time resize of an empty X11 desktop."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import manager


SCREEN = "Screen 0: minimum 320 x 200, current 320 x 200, maximum 16384 x 16384\n"
HEADLESS = SCREEN + "DP-1 disconnected (normal left inverted right x axis y axis)\nHDMI-1 disconnected\n"


class X11Test(unittest.TestCase):
    def test_es_display_takes_precedence_over_the_server_and_sockets(self):
        environ = b"DISPLAY=:7.0\0XAUTHORITY=/es/auth\0"
        with patch.object(Path, "read_bytes", return_value=environ), \
                patch.object(manager.sp, "run") as run:
            session = manager.x11_environment({}, "123")
            self.assertEqual(session, {"DISPLAY": ":7.0", "XAUTHORITY": "/es/auth"})
            run.assert_not_called()

    def test_native_server_beats_stale_socket_before_es_is_ready(self):
        for cmdline, display in ((b"/usr/bin/X\0:0\0", ":0"),
                                 (b"Xorg\0-nolisten\0tcp\0:3.0\0", ":3.0")):
            with self.subTest(cmdline=cmdline), \
                    patch.object(Path, "read_bytes", side_effect=[FileNotFoundError(), cmdline]), \
                    patch.object(manager.shutil, "which", return_value="/usr/bin/getLocalXDisplay"), \
                    patch.object(manager.sp, "run", return_value=subprocess.CompletedProcess(
                        [], 0, "2176\n")) as run:
                self.assertEqual(manager.x11_environment({}, "0")["DISPLAY"], display)
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[0], ["pgrep", "-x", "Xorg|X"])

    def test_ambiguous_or_missing_native_display_uses_local_helper(self):
        for pids, cmdline in (("", None), ("21\n22\n", None), ("21", FileNotFoundError()),
                              ("21", b"Xwayland\0:9\0"), ("21", b"Xorg\0localhost:10.0\0"),
                              ("21", b"Xorg\0:2\0:3\0"), ("21", b"Xorg\0-displayfd\x003\0")):
            with self.subTest(pids=pids, cmdline=cmdline), \
                    patch.object(Path, "read_bytes", side_effect=[b"DISPLAY=localhost:10.0\0", cmdline]), \
                    patch.object(manager.shutil, "which", return_value="/usr/bin/getLocalXDisplay"), \
                    patch.object(manager.sp, "run", side_effect=[
                        subprocess.CompletedProcess([], 0, pids),
                        subprocess.CompletedProcess([], 0, ":5\n")]) as run:
                self.assertEqual(manager.x11_environment({}, "123")["DISPLAY"], ":5")
                self.assertEqual(run.call_args.args[0], ["getLocalXDisplay"])

    def test_no_display_information_defaults_to_zero(self):
        with patch.object(Path, "read_bytes", side_effect=FileNotFoundError), \
                patch.object(manager.shutil, "which", return_value=None), \
                patch.object(manager.sp, "run", side_effect=subprocess.CalledProcessError(1, "pgrep")):
            self.assertEqual(manager.x11_environment({}, "0")["DISPLAY"], ":0")

    def test_only_empty_minimum_desktop(self):
        self.assertTrue(manager.x11_needs_resize(HEADLESS))
        for report in ("", SCREEN, HEADLESS.replace("current 320 x 200", "current 1920 x 1080"),
                       HEADLESS.replace("current 320 x 200", "current 3840 x 2160"),
                       HEADLESS.replace("maximum 16384 x 16384", "maximum 1280 x 720"),
                       HEADLESS + "DP-2 connected primary 320x200+0+0\n   320x200 60.00*\n",
                       HEADLESS + "DP-2 connected (normal left inverted right x axis y axis)",
                       HEADLESS + "DP-2 disconnected 320x200+0+0 (normal)",
                       HEADLESS + "DP-2 unknown connection (normal)", HEADLESS + "unparsed"):
            with self.subTest(report=report):
                self.assertFalse(manager.x11_needs_resize(report))

    def test_hdmi_returns_before_resize_or_probe_fails(self):
        connected = HEADLESS.replace("HDMI-1 disconnected", "HDMI-1 connected")
        for result in (subprocess.CompletedProcess([], 0, connected),
                       subprocess.CompletedProcess([], 1, HEADLESS),
                       subprocess.TimeoutExpired("xrandr", 5)):
            with self.subTest(result=result), tempfile.TemporaryDirectory() as work, \
                    patch.object(manager, "BASE", Path(work)), patch.object(manager.time, "sleep"), \
                    patch.object(manager, "xrandr", side_effect=[result]) as query:
                manager.x11_headless({}, HEADLESS)
                query.assert_called_once_with({}, "--query")

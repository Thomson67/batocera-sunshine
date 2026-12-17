"""Guards around the one-time resize of an empty X11 desktop."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import manager


SCREEN = "Screen 0: minimum 320 x 200, current 320 x 200, maximum 16384 x 16384\n"
HEADLESS = SCREEN + "DP-1 disconnected (normal left inverted right x axis y axis)\nHDMI-1 disconnected\n"


class X11Test(unittest.TestCase):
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

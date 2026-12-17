"""Run the adapted Batocera resolution helper with a simulated X server."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools import xorg_games


SCREEN = "Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 16384 x 16384\n"
HEADLESS = SCREEN + "DP-1 disconnected (normal left inverted right x axis y axis)\nHDMI-1 disconnected\n"


class XorgGamesTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.script = root / "batocera-resolution"
        original = b'#!/bin/sh\nprintf "native %s\\n" "$*"\n'
        self.script.write_bytes(xorg_games.adapt(original))
        stub = root / "xrandr"
        stub.write_text('#!/bin/sh\nprintf "%s" "$REPORT"\nexit "$STATUS"\n')
        stub.chmod(0o755)
        self.env = dict(PATH=f"{root}{os.pathsep}{os.defpath}", DISPLAY=":0", REPORT=HEADLESS, STATUS="0")

    def invoke(self, *args, **changes):
        result = subprocess.run(["/bin/sh", self.script, *args], env={**self.env, **changes},
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_headless_queries_and_mode_changes(self):
        self.assertEqual(self.invoke("currentResolution"), "1920x1080\n")
        self.assertEqual(self.invoke("currentMode"), "1920x1080.60.00\n")
        self.assertEqual(self.invoke("refreshRate"), "60.00\n")
        self.assertEqual(self.invoke("minTomaxResolution"), "")
        self.assertEqual(self.invoke("setMode", "max-1920x1080"), "")
        self.assertEqual(self.invoke("--screen", "HDMI-1", "currentResolution"),
                         "native --screen HDMI-1 currentResolution\n")
        self.assertEqual(self.invoke("currentOutput"), "native currentOutput\n")

    def test_other_displays_and_uncertain_probes_use_native_script(self):
        for changes in (dict(REPORT=HEADLESS.replace("HDMI-1 disconnected", "HDMI-1 connected")),
                        dict(REPORT=HEADLESS + "DP-2 disconnected 1920x1080+0+0 (normal)\n"),
                        dict(REPORT=HEADLESS + "DP-2 unknown connection (normal)\n"),
                        dict(REPORT=HEADLESS.replace("1920 x 1080", "3840 x 2160")),
                        dict(REPORT=""), dict(STATUS="1"), dict(DISPLAY=":1"),
                        dict(WAYLAND_DISPLAY="wayland-0")):
            with self.subTest(changes=changes):
                self.assertEqual(self.invoke("currentResolution", **changes), "native currentResolution\n")
                self.assertEqual(self.invoke("minTomaxResolution", **changes), "native minTomaxResolution\n")

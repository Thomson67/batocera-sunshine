"""DRM discovery and Xorg selection without touching real devices."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from tools.drm_outputs import Output, choose, outputs


SCREEN = "Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 16384 x 16384\n"
ORIENTATION = "(normal left inverted right x axis y axis)"
RETAINED = f"HDMI-1 disconnected 1920x1080+0+0 {ORIENTATION} 0mm x 0mm\n"


class Discovery(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def card(self, n, driver):
        gpu = self.root / f"0000:0{n}:00.0"
        (gpu / driver).mkdir(parents=True)
        (gpu / "driver").symlink_to(driver)
        card = self.root / f"card{n}"
        card.mkdir()
        (card / "device").symlink_to(gpu)
        port = self.root / f"card{n}-HDMI-A-1"
        port.mkdir()
        (port / "status").write_text("disconnected\n")
        (port / "enabled").write_text("disabled\n")
        (port / "edid").touch()
        return port

    def test_inventory(self):
        drivers = ["amdgpu", "i915", "xe", "nouveau"]
        for n, driver in enumerate(drivers + ["nvidia"]):
            port = self.card(n, driver)
            if n == 1:
                port.rename(self.root / "card1-DP-2")
        for non_external in ("Writeback-1", "DP-1-2", "eDP-1", "Virtual-1", "HDMI-B-1"):
            (self.root / f"card0-{non_external}").mkdir()
        hdmi = self.root / "card0-HDMI-A-1"
        (hdmi / "status").write_text("connected\n")
        (hdmi / "enabled").write_text("enabled\n")
        (hdmi / "edid").write_bytes(b"EDID")
        (hdmi / "connector_id").write_text("43\n")
        found = outputs(self.root)
        self.assertEqual([x.driver for x in found], drivers)
        self.assertEqual(found[0], Output(hdmi, "HDMI-A-1", "0000:00:00.0",
                                          "amdgpu", True, b"EDID", True, 43))
        self.assertEqual(found[1].connector, "DP-2")
        self.assertIsNone(found[1].connector_id)
        self.assertEqual((hdmi / "edid").read_bytes(), b"EDID")

    def test_bad_sysfs_reading_does_not_count_as_disconnected(self):
        port = self.card(0, "xe")
        for node, val in (("status", "unknown"), ("enabled", ""), ("connector_id", "x")):
            path = port / node
            old = path.read_text() if path.exists() else ""
            path.write_text(val)
            with self.assertRaises(RuntimeError):
                outputs(self.root)
            path.write_text(old)


class Selection(unittest.TestCase):
    def setUp(self):
        self.hdmi = Output(Path("card0-HDMI-A-1"), "HDMI-A-1", "0000:02:00.0",
                           "amdgpu", False, b"", False, 42)
        self.dp = replace(self.hdmi, path=Path("card0-DP-1"), connector="DP-1", connector_id=77)
        self.both = [self.dp, self.hdmi]
        self.idle = SCREEN + f"DP-1 disconnected {ORIENTATION}\nHDMI-1 disconnected {ORIENTATION}\n"

    def test_disconnected_priority(self):
        self.assertEqual(choose(self.both, self.idle), (self.hdmi, "HDMI-1"))
        primary = self.idle.replace("DP-1 disconnected", "DP-1 disconnected primary")
        self.assertEqual(choose(self.both, primary), (self.dp, "DP-1"))
        self.assertEqual(choose(self.both, primary, (self.hdmi.bdf, "HDMI-A-1")),
                         (self.hdmi, "HDMI-1"))
        with self.assertRaises(RuntimeError):
            choose(self.both, primary, ("0000:04:00.0", "HDMI-A-1"))
        self.assertEqual(choose([self.dp], self.idle.replace("DP-1", "DP-0")), (self.dp, "DP-0"))
        boot = self.idle.replace("1920 x 1080", "320 x 200").replace("HDMI-1", "HDMI-A-0")
        self.assertEqual(choose(self.both, boot), (self.hdmi, "HDMI-A-0"))

    def test_multiple_outputs_with_and_without_ids(self):
        other = replace(self.hdmi, path=Path("card0-HDMI-A-2"), connector="HDMI-A-2", connector_id=51)
        plain = SCREEN + "HDMI-A-1 disconnected\nHDMI-A-0 disconnected\n"
        self.assertEqual(choose([other, self.hdmi], plain), (self.hdmi, "HDMI-A-0"))
        swapped = plain.replace("HDMI-A-0", "\tCONNECTOR_ID: 42\n\t\tsupported: 42\nHDMI-A-0")
        swapped += "\tCONNECTOR_ID: 51\n"
        self.assertEqual(choose([other, self.hdmi], swapped), (self.hdmi, "HDMI-A-1"))
        for bad in ("\tCONNECTOR_ID: 2", "\tCONNECTOR_ID: none",
                    "\tCONNECTOR_ID: 42\n\tCONNECTOR_ID: 42"):
            with self.assertRaises(RuntimeError):
                choose([self.hdmi], self.idle + bad)

    def test_multiple_gpus_require_a_unique_mapping(self):
        gpu2 = replace(self.dp, bdf="0000:04:00.0", path=Path("card1-DP-1"))
        with self.assertRaises(RuntimeError):
            choose([gpu2, self.hdmi], self.idle)
        self.assertEqual(choose([gpu2, self.hdmi], self.idle, (gpu2.bdf, gpu2.connector)),
                         (gpu2, "DP-1"))
        report = self.idle + "\tCONNECTOR_ID: 42\n"
        self.assertEqual(choose([gpu2, self.hdmi], report), (self.hdmi, "HDMI-1"))
        collision = replace(self.hdmi, bdf=gpu2.bdf, path=Path("card1-HDMI-A-1"))
        with self.assertRaises(RuntimeError):
            choose([collision, self.hdmi], report)
        with self.assertRaises(RuntimeError):
            choose([replace(collision, connector_id=None), self.hdmi], report)

    def test_retained_desktop_only_on_matching_port(self):
        enabled = replace(self.hdmi, enabled=True)
        report = SCREEN + "DP-1 disconnected primary\n" + RETAINED
        self.assertEqual(choose([self.dp, enabled], report), (enabled, "HDMI-1"))
        with self.assertRaises(RuntimeError):
            choose(self.both, report)
        for bad in (self.idle, report.replace("0mm x 0mm", "543mm x 302mm"),
                    report.replace("+0+0", "+0+1"), report.replace("HDMI-1", "HDMI-2"),
                    report.replace("1920 x 1080", "320 x 200"), report + "DP-2 connected\n"):
            with self.assertRaises(RuntimeError):
                choose([enabled, self.dp], bad)

    def test_retained_full_desktop_at_other_resolutions(self):
        enabled = replace(self.dp, enabled=True)
        for width, height in ((3840, 2160), (1280, 720)):
            report = (SCREEN.replace("1920 x 1080", f"{width} x {height}")
                      + RETAINED.replace("HDMI-1", "DisplayPort-0")
                      .replace("1920x1080", f"{width}x{height}"))
            self.assertEqual(choose([enabled], report), (enabled, "DisplayPort-0"))
            with self.assertRaises(RuntimeError):
                choose([enabled], report.replace("+0+0", "+0+1080"))
            with self.assertRaises(RuntimeError):
                choose([enabled], report.replace(f"{width}x{height}", "1920x1080"))

    def test_reject_active_unknown_and_ambiguous(self):
        for bad in ("", SCREEN, self.idle + "DP-2 connected\n", self.idle + "eDP-1 connected\n",
                    self.idle + "DP-2 unknown connection\n", self.idle + "HDMI-1 disconnected\n",
                    self.idle + "HDMI-A-1 disconnected\n", SCREEN + "DP-1-1 disconnected\n",
                    SCREEN + "DP-1 disconnected\n\tCONNECTOR_ID: 77\n\tPATH: mst:23-1\n"):
            with self.assertRaises(RuntimeError):
                choose(self.both, bad)
        for bad in (replace(self.dp, connected=True), replace(self.dp, edid=b"EDID")):
            with self.assertRaises(RuntimeError):
                choose([bad, self.hdmi], self.idle)

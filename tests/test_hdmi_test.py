"""Exercise the HDMI test's EDID and xrandr checks without accessing a GPU."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import hdmi_test


SCREEN = "Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 16384 x 16384\n"
ROTATION = "(normal left inverted right x axis y axis)"
EMPTY = (SCREEN + f"DP-1 disconnected {ROTATION}\nHDMI-1 disconnected {ROTATION}\n"
         + "".join(f"DP-{n} disconnected {ROTATION}\n" for n in range(2, 9)))
RETAINED = EMPTY.replace(f"HDMI-1 disconnected {ROTATION}",
                         f"HDMI-1 disconnected 1920x1080+0+0 {ROTATION} 0mm x 0mm")
ACTIVE = (SCREEN + f"DP-1 disconnected {ROTATION}\n"
          f"HDMI-1 connected primary 1920x1080+0+0 {ROTATION} 543mm x 302mm\n"
          "   3840x2160     30.00   24.00\n"
          "   1920x1080    120.00   60.00*+  59.94   50.00\n"
          "   1280x720      60.00   50.00\n"
          f"DP-2 disconnected {ROTATION}\n")


def edid(extensions=1):
    """Construct independent checksummed blocks, with no monitor identifiers."""
    data = bytearray(128 * (1 + extensions))
    data[:8] = bytes.fromhex("00 ff ff ff ff ff ff 00")
    data[18:20] = b"\x01\x04"
    data[126] = extensions
    for offset in range(0, len(data), 128):
        if offset:
            data[offset:offset + 2] = b"\x02\x03"
        data[offset + 127] = -sum(data[offset:offset + 127]) % 256
    return bytes(data)


class EdidTest(unittest.TestCase):
    def test_accepts_one_to_four_blocks(self):
        for extensions in range(4):
            with self.subTest(extensions=extensions):
                self.assertTrue(hdmi_test.valid_edid(edid(extensions)))

    def test_rejects_bad_size_header_and_extension_count(self):
        valid = edid()
        bad_header = b"\xff\x00" + valid[2:]  # Preserve the checksum.
        for data in (b"", valid[:127], valid[:-1], valid + b"\x00", edid(4),
                     bad_header, valid[:128], edid(0) + valid[128:]):
            with self.subTest(length=len(data), header=data[:8], count=data[126:127]):
                self.assertFalse(hdmi_test.valid_edid(data))

    def test_checks_every_block_independently(self):
        data = bytearray(edid(3))
        data[128] += 1
        data[384] -= 1
        self.assertEqual(sum(data) % 256, 0)
        self.assertFalse(hdmi_test.valid_edid(bytes(data)))
        data = bytearray(edid(0))
        data[42] ^= 1
        self.assertFalse(hdmi_test.valid_edid(bytes(data)))


class HoldTest(unittest.TestCase):
    """Run the entire apply/undo sequence against disposable DRM nodes."""
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.port = self.root / "card0-HDMI-A-1"
        self.port.mkdir()
        self.status, self.override, self.force = (
            self.port / x for x in ("status", "edid_override", "force"))
        self.status.write_text("disconnected")
        (self.port / "edid").touch()
        (self.port / "enabled").write_text("disabled")
        self.before = EMPTY
        self.force.write_text("unspecified")
        self.override.touch()
        self.state = self.root / "active.json"
        self.events = []
        self.bad_mode = False
        self.enterContext(patch.multiple(hdmi_test, DRM=self.root, STATE=self.state,
                                        FIRMWARE=self.root / "edid_firmware",
                                        nodes=lambda root, port: (self.status, self.override, self.force),
                                        write=self.write, run=self.run_video))
        self.enterContext(patch.object(hdmi_test.time, "sleep"))

    def write(self, node, value):
        self.events.append(value)
        if node == self.override:
            node.write_bytes(b"" if value == b"reset" else value)
        elif node == self.status and value in (b"on", b"detect"):
            self.force.write_text("on" if value == b"on" else "unspecified")
            node.write_text("connected" if value == b"on" else "disconnected")
        else:
            self.fail(str(node))

    def run_video(self, *args):
        if args == ("xrandr", "--query"):
            return ACTIVE if self.force.read_text() == "on" else self.before
        if args == ("batocera-resolution", "currentResolution"):
            return "" if self.bad_mode else "1920x1080"
        if args == ("xrandr", "--listactivemonitors"):
            return "Monitors: 1\n 0: +*HDMI-1 1920/543x1080/302+0+0 HDMI-1"
        self.assertEqual(args[:3], ("xrandr", "--output", "HDMI-1"))
        self.events.append(args[3:])
        return ""

    def apply(self):
        hdmi_test.apply(self.root, str(self.port), edid())

    def check_restored(self):
        self.assertEqual(self.events, [edid(), b"on",
                          ("--mode", "1920x1080", "--rate", "60", "--primary"),
                          b"reset", b"detect", ("--off", "--fb", "1920x1080")])
        self.assertFalse(self.state.exists())
        self.assertEqual(self.override.read_bytes(), b"")
        self.assertEqual(self.force.read_text(), "unspecified")

    def test_on_and_off(self):
        self.apply()
        self.assertTrue(self.state.exists())
        self.assertEqual(self.override.read_bytes(), edid())
        hdmi_test.undo(self.root)
        self.check_restored()

    def test_retained_hdmi_crtc(self):
        self.before = RETAINED
        (self.port / "enabled").write_text("enabled")
        self.apply()
        self.assertEqual(self.override.read_bytes(), edid())
        hdmi_test.undo(self.root)
        self.assertEqual(self.events[-2:], [b"reset", b"detect"])

    def test_retained_geometry_requires_matching_empty_hdmi(self):
        self.before = RETAINED
        with self.assertRaises(RuntimeError):
            self.apply()
        (self.port / "enabled").write_text("enabled")
        (self.port / "edid").write_bytes(edid())
        with self.assertRaises(RuntimeError):
            self.apply()
        (self.port / "edid").write_bytes(b"")
        for report in (RETAINED.replace("0mm x 0mm", "543mm x 302mm"),
                       RETAINED.replace("1920x1080+0+0", "1920x1080+1+0"),
                       RETAINED.replace("HDMI-1", "HDMI-2"),
                       RETAINED.replace("DP-1 disconnected", "DP-1 connected"),
                       RETAINED.replace("DP-1 disconnected", "DP-1 disconnected 1920x1080+0+0")):
            self.before = report
            with self.assertRaises(RuntimeError):
                self.apply()
        self.assertEqual(self.events, [])

    def test_rollback_after_failed_verification(self):
        self.bad_mode = True
        with self.assertRaises(RuntimeError):
            self.apply()
        self.check_restored()

    def test_foreign_override_and_force(self):
        self.override.write_bytes(edid(2))
        with self.assertRaises(RuntimeError):
            self.apply()
        self.override.write_bytes(b"")
        self.force.write_text("off")
        with self.assertRaises(RuntimeError):
            self.apply()
        self.assertEqual(self.events, [])
        self.force.write_text("unspecified")
        self.apply()
        self.override.write_bytes(edid(2))
        with self.assertRaises(RuntimeError):
            hdmi_test.undo(self.root)
        self.assertEqual(self.override.read_bytes(), edid(2))
        self.assertNotIn(b"reset", self.events)


class XrandrTest(unittest.TestCase):
    def test_single_idle_hdmi(self):
        for name in ("HDMI-1", "HDMI-A-0"):
            report = EMPTY.replace("HDMI-1", name)
            self.assertEqual(hdmi_test.hdmi_name(report), name)

    def test_refuses_connected_active_or_ambiguous_outputs(self):
        for report in ("", SCREEN, SCREEN + "DP-1 disconnected\n", ACTIVE,
                       EMPTY + "HDMI-2 disconnected\n", EMPTY + "HDMI-A-0 disconnected\n",
                       EMPTY.replace("HDMI-1 disconnected", "HDMI-1 connected"),
                       EMPTY.replace("DP-2 disconnected", "DP-2 connected"),
                       EMPTY.replace("DP-1 disconnected", "DP-1 unknown connection"),
                       EMPTY.replace("HDMI-1 disconnected", "HDMI-1 disconnected primary 1920x1080+0+0"),
                       EMPTY.replace("DP-8 disconnected", "DP-8 disconnected 1280x720+1920+0")):
            with self.subTest(report=report):
                with self.assertRaises(RuntimeError):
                    hdmi_test.hdmi_name(report)

    def test_active_full_hd_mode(self):
        self.assertTrue(hdmi_test.active_1080(ACTIVE, "HDMI-1"))
        for rate in ("59.00", "59.94", "60.00", "61.00"):
            report = ACTIVE.replace("HDMI-1 connected primary", "HDMI-A-0 connected")
            report = report.replace("60.00*+  59.94", f"60.00 + {rate}*")
            with self.subTest(rate=rate):
                self.assertTrue(hdmi_test.active_1080(report, "HDMI-A-0"))

    def test_refuses_wrong_desktop_output_or_refresh_rate(self):
        idle = ACTIVE.replace("60.00*+", "60.00 +")
        other = idle.split("DP-2 disconnected")[0] + (
            f"DP-2 connected 1920x1080+0+0 {ROTATION}\n   1920x1080  60.00*\n")
        for report in ("", EMPTY, ACTIVE.replace("current 1920 x 1080", "current 320 x 200"),
                       ACTIVE.replace("HDMI-1 connected", "HDMI-1 disconnected"),
                       ACTIVE.replace("HDMI-1 connected", "HDMI-10 connected"),
                       ACTIVE.replace("1920x1080+0+0", "1920x1080+100+0"),
                       ACTIVE.replace("1920x1080+0+0", "1280x720+0+0"),
                       idle, other,
                       ACTIVE.replace("60.00*+", "58.99*+"),
                       ACTIVE.replace("60.00*+", "61.01*+"),
                       ACTIVE.replace("120.00   60.00*+", "120.00*  60.00 +"),
                       idle.replace("1280x720      60.00", "1280x720      60.00*")):
            with self.subTest(report=report):
                self.assertFalse(hdmi_test.active_1080(report, "HDMI-1"))

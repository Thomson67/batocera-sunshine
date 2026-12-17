"""Exercise the Xorg service's EDID and xrandr checks without accessing a GPU."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

from tools import headless_x11 as x11
from tools.fallback_edid import fallback_edid
import json
from contextlib import nullcontext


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
                self.assertTrue(x11.valid_edid(edid(extensions)))

    def test_rejects_bad_size_header_and_extension_count(self):
        valid = edid()
        bad_header = b"\xff\x00" + valid[2:]  # Preserve the checksum.
        for data in (b"", valid[:127], valid[:-1], valid + b"\x00", edid(4),
                     bad_header, valid[:128], edid(0) + valid[128:]):
            with self.subTest(length=len(data), header=data[:8], count=data[126:127]):
                self.assertFalse(x11.valid_edid(data))

    def test_checks_every_block_independently(self):
        data = bytearray(edid(3))
        data[128] += 1
        data[384] -= 1
        self.assertEqual(sum(data) % 256, 0)
        self.assertFalse(x11.valid_edid(bytes(data)))
        data = bytearray(edid(0))
        data[42] ^= 1
        self.assertFalse(x11.valid_edid(bytes(data)))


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
        gpu = self.root / "0000:03:00.0"
        (gpu / "amdgpu").mkdir(parents=True)
        (gpu / "driver").symlink_to("amdgpu")
        (self.root / "card0").mkdir()
        (self.root / "card0/device").symlink_to(gpu)
        self.status.write_text("disconnected")
        (self.port / "edid").touch()
        (self.port / "enabled").write_text("disabled")
        self.before = EMPTY
        self.force.write_text("unspecified")
        self.override.touch()
        self.state = self.root / "active.json"
        self.events = []
        self.bad_mode = False
        self.enterContext(patch.multiple(x11, DRM=self.root, STATE=self.state,
                                        PROFILE=self.root / "profile", SOURCE=self.root / "source",
                                        debugfs=lambda: nullcontext(self.root),
                                        FIRMWARE=self.root / "edid_firmware",
                                        nodes=lambda root, port: (self.status, self.override, self.force),
                                        write=self.write, run=self.run_video))
        self.enterContext(patch.object(x11.time, "sleep"))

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
        if args in (("xrandr", "--query"), ("xrandr", "--prop")):
            return ACTIVE if self.force.read_text() == "on" else self.before
        if args == ("batocera-resolution", "currentResolution"):
            return "" if self.bad_mode else "1920x1080"
        if args == ("xrandr", "--listactivemonitors"):
            return "Monitors: 1\n 0: +*HDMI-1 1920/543x1080/302+0+0 HDMI-1"
        self.assertEqual(args[:3], ("xrandr", "--output", "HDMI-1"))
        self.events.append(args[3:])
        return ""

    def apply(self):
        x11.store_profile("0000:03:00.0", "HDMI-A-1", edid())
        x11.automatic()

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
        x11.undo(self.root)
        self.check_restored()

    def test_retained_hdmi_crtc(self):
        self.before = RETAINED
        (self.port / "enabled").write_text("enabled")
        self.apply()
        self.assertEqual(self.override.read_bytes(), edid())
        x11.undo(self.root)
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
            x11.undo(self.root)
        self.assertEqual(self.override.read_bytes(), edid(2))
        self.assertNotIn(b"reset", self.events)


    def test_cold_boot_no_display_no_data_and_reboot(self):
        self.before = EMPTY.replace("1920 x 1080", "320 x 200")
        x11.automatic()
        self.assertEqual(self.events[:2], [fallback_edid(), b"on"])
        self.assertEqual(json.loads(self.state.read_text())["source"], "fallback")
        self.assertFalse(x11.PROFILE.exists())
        x11.automatic()
        self.assertEqual(len(self.events), 3)
        x11.disable()
        self.assertFalse(self.state.exists())
        self.assertFalse(self.override.read_bytes())
        x11.automatic()
        self.assertEqual(self.events[-3:-1], [fallback_edid(), b"on"])

    def test_learn_then_unplug_even_with_retained_crtc(self):
        self.before = ACTIVE
        (self.port / "enabled").write_text("enabled")
        self.status.write_text("connected")
        (self.port / "edid").write_bytes(edid())
        x11.automatic()
        self.assertFalse(self.events)
        self.assertEqual(x11.profile()[1], edid())
        self.assertEqual(x11.PROFILE.stat().st_mode & 0o777, 0o600)
        with patch.object(x11.os, "replace", side_effect=AssertionError):
            x11.automatic()  # do not rewrite an unchanged EDID
        self.before = RETAINED
        self.status.write_text("disconnected")
        (self.port / "edid").write_bytes(b"")
        x11.automatic()
        self.assertEqual(self.events[:2], [edid(), b"on"])
        self.assertEqual(json.loads(self.state.read_text())["source"], "screen")
        x11.disable()
        self.assertEqual(self.events[-2:], [b"reset", b"detect"])
        self.assertFalse(x11.PROFILE.exists())

    def test_adopt_legacy_override_without_modeset(self):
        self.apply()
        info = json.loads(self.state.read_text())
        for key in ("source", "managed", "bdf"):
            info.pop(key)
        self.state.write_text(json.dumps(info))
        x11.PROFILE.unlink()
        self.events.clear()
        x11.automatic()
        self.assertEqual(x11.profile()[1], edid())
        self.assertFalse(self.events)
        x11.disable()
        self.assertEqual(self.events[:2], [b"reset", b"detect"])

    def test_unknown_owner_or_invalid_state_never_replaces_profile(self):
        self.apply()
        info = json.loads(self.state.read_text())
        self.events.clear()
        saved = x11.PROFILE.read_bytes()
        for data in (dict(info, managed="other-owner"), dict(info, name=""), [], {}):
            with self.subTest(data=data):
                self.state.write_text(json.dumps(data))
                before = self.state.read_bytes()
                for action in (x11.automatic, x11.disable):
                    with self.assertRaises(RuntimeError):
                        action()
                self.assertEqual(self.state.read_bytes(), before)
                self.assertEqual(x11.PROFILE.read_bytes(), saved)
                self.assertEqual(self.events, [])

    def test_successful_verification_requires_no_monitor_dump(self):
        with patch.object(x11, "run", side_effect=self.run_video) as run, patch("builtins.print") as log:
            self.apply()
        self.assertNotIn(call("xrandr", "--listactivemonitors"), run.call_args_list)
        self.assertNotIn("Screen 0:", str(log.call_args_list))

    def test_idle_but_connected_display_uses_real_mode_without_override(self):
        self.before = (ACTIVE.replace("current 1920 x 1080", "current 320 x 200")
                       .replace(" primary 1920x1080+0+0", "").replace("60.00*+", "60.00+"))
        self.status.write_text("connected")
        (self.port / "edid").write_bytes(edid())
        def video(*args):
            if args == ("xrandr", "--listactivemonitors") and not self.events:
                return "Monitors: 0"
            if args == ("xrandr", "--query") and self.events:
                return ACTIVE
            return self.run_video(*args)
        with patch.object(x11, "run", side_effect=video):
            x11.automatic()
        self.assertEqual(self.events, [("--mode", "1920x1080", "--rate", "60", "--primary")])
        self.assertFalse(self.state.exists())
        self.assertEqual(x11.profile()[1], edid())

    def test_recover_output_disabled_after_service_restart(self):
        x11.automatic()
        def video(*args):
            if args == ("xrandr", "--query") and len(self.events) == 3:
                return ACTIVE.replace(" primary 1920x1080+0+0", "").replace("60.00*+", "60.00+")
            return self.run_video(*args)
        with patch.object(x11, "run", side_effect=video):
            x11.automatic()
        self.assertEqual(self.events[2:], [("--mode", "1920x1080", "--rate", "60", "--primary")] * 2)

    def test_real_display_on_another_port_releases_owned_override(self):
        self.apply()
        other = self.root / "card1-eDP-1"
        other.mkdir()
        (other / "status").write_text("connected")
        (other / "enabled").write_text("enabled")
        self.before = SCREEN + "eDP-1 connected primary 1920x1080+0+0\n"
        x11.automatic()
        self.assertEqual(self.events[-2:], [b"reset", b"detect"])
        self.assertFalse(x11.STATE.exists())
        self.assertTrue(x11.PROFILE.exists())

    def test_foreign_gpu_with_same_port_number(self):
        other = self.root / "card1-HDMI-A-1"
        other.mkdir()
        (other / "status").write_text("disconnected")
        (other / "enabled").write_text("disabled")
        with self.assertRaises(RuntimeError):
            x11.automatic()
        self.assertFalse(self.events)

    def test_recover_after_card_number_change_but_never_mix_gpus(self):
        x11.store_profile("0000:03:00.0", "HDMI-A-1", edid())
        self.port = self.port.rename(self.root / "card2-HDMI-A-1")
        (self.root / "card0").rename(self.root / "card2")
        self.status, self.override, self.force = (self.port / x for x in ("status", "edid_override", "force"))
        x11.automatic()
        self.assertEqual(self.events[:2], [edid(), b"on"])
        self.assertEqual(json.loads(self.state.read_text())["port"], str(self.port))
        x11.undo(self.root)
        x11.store_profile("0000:04:00.0", "HDMI-A-1", edid(2))
        x11.automatic()
        self.assertEqual(self.events[-3], fallback_edid())

    def test_display_reconnected_before_write(self):
        with patch.object(x11, "run", side_effect=[EMPTY, EMPTY, ACTIVE]), self.assertRaises(RuntimeError):
            x11.automatic()
        self.assertFalse(self.events)

    def test_other_gpu_or_firmware_is_preserved(self):
        x11.FIRMWARE.write_text("custom.bin")
        x11.automatic()
        x11.FIRMWARE.unlink()
        other = self.root / "card1-eDP-1"
        other.mkdir()
        (other / "status").write_text("connected")
        (other / "enabled").write_text("enabled")
        with self.assertRaises(RuntimeError):
            x11.automatic()
        self.assertFalse(self.events)

    def test_bad_profile_preserved(self):
        x11.store_profile("0000:03:00.0", "HDMI-A-1", edid())
        x11.PROFILE.write_text("{}")
        with self.assertRaises(RuntimeError):
            x11.automatic()
        self.assertEqual(x11.PROFILE.read_text(), "{}")
        self.assertEqual(self.events, [])

    def test_recover_when_no_full_hd_in_saved_edid(self):
        def video(*args):
            if self.override.read_bytes() == edid() and args == ("xrandr", "--query"):
                return ACTIVE.replace("1920x1080", "1600x900")
            return self.run_video(*args)
        with patch.object(x11, "run", side_effect=video):
            self.apply()
        self.assertEqual(self.events[:4], [edid(), b"on", b"reset", b"detect"])
        self.assertEqual(self.events[-3:-1], [fallback_edid(), b"on"])
        self.assertEqual(x11.profile()[1], edid())


class XrandrTest(unittest.TestCase):
    def test_active_full_hd_mode(self):
        self.assertTrue(x11.active_1080(ACTIVE, "HDMI-1"))
        for rate in ("59.00", "59.94", "60.00", "61.00"):
            report = ACTIVE.replace("HDMI-1 connected primary", "HDMI-A-0 connected")
            report = report.replace("60.00*+  59.94", f"60.00 + {rate}*")
            with self.subTest(rate=rate):
                self.assertTrue(x11.active_1080(report, "HDMI-A-0"))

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
                self.assertFalse(x11.active_1080(report, "HDMI-1"))

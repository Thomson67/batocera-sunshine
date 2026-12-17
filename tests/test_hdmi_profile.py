"""Persist and restore EDIDs against temporary sysfs and debugfs fixtures."""
from contextlib import nullcontext
import hashlib
import json
import re
import signal
import unittest
from unittest.mock import patch

import test_hdmi_test as fixtures
from tools import hdmi_test as hdmi


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.fx = fx = fixtures.HoldTest()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        self.gpu = fx.root / "0000:03:00.0"
        (self.gpu / "amdgpu").mkdir(parents=True)
        (self.gpu / "driver").symlink_to("amdgpu")
        (fx.root / "card0").mkdir()
        (fx.root / "card0/device").symlink_to(self.gpu)
        pattern = re.compile(r"(" + re.escape(str(fx.root)) + r"/(card\d+)-(HDMI-A-\d+))")
        self.enterContext(patch.multiple(hdmi, PORT=pattern, PROFILE=fx.root / "profile",
                                        SOURCE=fx.root / "source", debugfs=lambda: nullcontext(fx.root)))
        self.capture = self.enterContext(patch.object(hdmi, "capture",
                                         return_value=(str(fx.port), fixtures.edid())))

    def activate(self):
        self.fx.apply()
        hdmi.STATE.chmod(0o600)

    def test_preserve_live_override_then_disable(self):
        self.activate()
        before = self.fx.events.copy()
        hdmi.save()
        hdmi.restore()
        self.assertEqual(self.fx.events, before)
        self.capture.assert_not_called()
        self.assertEqual(hdmi.PROFILE.stat().st_mode & 0o777, 0o600)
        info, data = hdmi.profile()
        self.assertEqual(info["bdf"], self.gpu.name)
        self.assertEqual(info["connector"], "HDMI-A-1")
        self.assertEqual(info["digest"], hashlib.sha256(fixtures.edid()).hexdigest())
        self.assertEqual(data, fixtures.edid())
        hdmi.disable()
        self.assertFalse(hdmi.PROFILE.exists())
        self.fx.check_restored()

    def test_foreign_override_and_unrelated_runtime_state(self):
        self.activate()
        hdmi.save()
        self.fx.override.write_bytes(fixtures.edid(2))
        with self.assertRaises(RuntimeError):
            hdmi.save()
        self.capture.assert_not_called()
        # A separate, later HDMI test must survive disabling the saved profile.
        info = json.loads(hdmi.STATE.read_text())
        info["digest"] = hashlib.sha256(fixtures.edid(2)).hexdigest()
        hdmi.STATE.write_text(json.dumps(info))
        hdmi.disable()
        self.assertFalse(hdmi.PROFILE.exists())
        self.assertTrue(hdmi.STATE.exists())
        self.assertNotIn(b"reset", self.fx.events)

    def test_private_manual_source_and_disable_before_activation(self):
        hdmi.SOURCE.mkdir(mode=0o700)
        port, blob = hdmi.SOURCE / "port", hdmi.SOURCE / "edid.bin"
        port.write_text(str(self.fx.port) + "\n")
        port.chmod(0o600)
        blob.write_bytes(fixtures.edid())
        blob.chmod(0o644)
        with self.assertRaises(RuntimeError):
            hdmi.save()
        blob.chmod(0o600)
        hdmi.save()
        self.capture.assert_not_called()
        with patch.object(hdmi, "run", side_effect=AssertionError):
            hdmi.disable()
        self.assertFalse(hdmi.PROFILE.exists())
        self.assertTrue(blob.exists())
        self.assertEqual(self.fx.events, [])

    def test_recover_after_card_renumbering(self):
        fx = self.fx
        hdmi.save()
        self.capture.assert_called_once_with()
        (fx.root / "card0").rename(fx.root / "card2")
        fx.port = fx.port.rename(fx.root / "card2-HDMI-A-1")
        fx.status, fx.override, fx.force = (fx.port / n for n in ("status", "edid_override", "force"))
        hdmi.restore()
        self.assertEqual(json.loads(hdmi.STATE.read_text())["port"], str(fx.port))
        self.assertEqual(fx.events[:2], [fixtures.edid(), b"on"])
        self.capture.assert_called_once_with()

    def test_interrupted_restore_rolls_back_without_forgetting_profile(self):
        hdmi.save()
        def interrupted(node, data):
            self.fx.write(node, data)
            if data == b"on":
                # The CLI translates a stop signal into KeyboardInterrupt.
                signal.default_int_handler(signal.SIGTERM, None)

        with patch.object(hdmi, "write", interrupted), self.assertRaises(KeyboardInterrupt):
            hdmi.restore()
        self.assertEqual(self.fx.events[2:4], [b"reset", b"detect"])
        self.assertFalse(hdmi.STATE.exists())
        self.assertTrue(hdmi.PROFILE.exists())

    def test_preserve_real_display_or_changed_gpu(self):
        hdmi.save()
        self.fx.status.write_text("connected")
        hdmi.restore()
        self.fx.status.write_text("disconnected")
        self.fx.before = fixtures.ACTIVE
        hdmi.restore()
        self.fx.before = fixtures.EMPTY
        other = self.gpu.rename(self.fx.root / "0000:04:00.0")
        device = self.fx.root / "card0/device"
        device.unlink()
        device.symlink_to(other)
        with self.assertRaises(RuntimeError):
            hdmi.restore()
        self.assertFalse(hdmi.STATE.exists())
        self.assertEqual(self.fx.events, [])

    def test_atomic_save_and_refuse_invalid_or_foreign_profile(self):
        hdmi.save()
        before = hdmi.PROFILE.read_bytes()
        with patch.object(hdmi.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            hdmi.save()
        self.assertEqual(hdmi.PROFILE.read_bytes(), before)
        info = json.loads(before)
        info["edid"] = fixtures.edid(2).hex()
        hdmi.PROFILE.write_text(json.dumps(info))
        with self.assertRaises(RuntimeError):
            hdmi.restore()
        hdmi.PROFILE.write_text("{}")
        for action in (hdmi.save, hdmi.restore, hdmi.disable):
            with self.assertRaises(RuntimeError):
                action()
        self.assertEqual(hdmi.PROFILE.read_text(), "{}")
        self.assertEqual(self.fx.events, [])

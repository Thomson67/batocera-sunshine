"""Verify the synthetic EDID independently of a connected display."""
import unittest

from tools.fallback_edid import fallback_edid
from tools.headless_x11 import valid_edid


class FallbackEdidTest(unittest.TestCase):
    def test_fixed_private_display_identity_and_checksums(self):
        data = fallback_edid()
        self.assertIsInstance(data, bytes)
        self.assertEqual(data, fallback_edid())
        self.assertEqual(len(data), 256)
        self.assertTrue(valid_edid(data))
        self.assertEqual(data[12:16], bytes(4))  # no serial number
        self.assertEqual(data[18:20], b"\x01\x03")
        self.assertEqual(data[77:90], b"Batocera FHD\n")
        self.assertEqual(data[126], 1)

    def test_exact_vic_16_detailed_timing(self):
        edid = fallback_edid()
        self.assertTrue(edid[24] & 2)  # preferred timing
        d = edid[54:72]
        clock = int.from_bytes(d[:2], "little") * 10000
        width, hblank = d[2] + ((d[4] >> 4) << 8), d[3] + ((d[4] & 15) << 8)
        height, vblank = d[5] + ((d[7] >> 4) << 8), d[6] + ((d[7] & 15) << 8)
        self.assertEqual((width, hblank, height, vblank), (1920, 280, 1080, 45))
        self.assertEqual(clock, 148500000)
        self.assertEqual(clock, 60 * (width + hblank) * (height + vblank))
        self.assertEqual((d[8], d[9], d[10] >> 4, d[10] & 15, d[11]), (88, 44, 4, 5, 0))
        self.assertEqual(d[17], 0x1E)  # progressive, separate positive sync

    def test_cta_hdmi_video_only(self):
        cta = fallback_edid()[128:]
        self.assertEqual(cta[:2], b"\x02\x03")
        self.assertEqual(cta[3], 0x81)  # one native detailed timing, no audio
        blocks = {}
        pos = 4
        while pos < cta[2]:
            tag, length = cta[pos] >> 5, cta[pos] & 31
            blocks[tag] = cta[pos + 1:pos + 1 + length]
            pos += 1 + length
        self.assertEqual(pos, cta[2])
        self.assertEqual(set(blocks), {2, 3, 7})
        self.assertEqual(blocks[2], bytes([16]))
        self.assertEqual(int.from_bytes(blocks[3][:3], "little"), 0x000C03)
        self.assertEqual(blocks[3][6] * 5, 165)  # maximum TMDS clock in MHz
        self.assertEqual(blocks[7], b"\x00\x4a")

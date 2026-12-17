"""Synthetic RGB-only HDMI display for an unplugged connector."""


def fallback_edid() -> bytes:
    """Build EDID 1.3 and CTA-861 blocks for a fixed 1080p60 display."""
    base = bytearray(128)
    base[:8] = b"\x00" + b"\xff" * 6 + b"\x00"
    base[8:10] = ((2 << 10) | (1 << 5) | 20).to_bytes(2, "big")  # BAT
    base[10:12] = (1080).to_bytes(2, "little")
    # No serial number. Nominal size 480 × 270 mm, gamma 2.2, preferred DTD.
    base[17:25] = bytes((2025 - 1990, 1, 3, 0x80, 48, 27, 120, 0x0E))
    base[25:35] = bytes.fromhex("ee 91 a3 54 4c 99 26 0f 50 54")  # standard sRGB
    base[35] = 0x20  # HDMI baseline 640×480p60
    base[38:54] = b"\x01\x01" * 8  # unused standard timings

    # CTA VIC 16: 148.500 MHz / (2200 × 1125) = 60 Hz, +HSync +VSync.
    def pair(a, b):
        return bytes((a & 255, b & 255, (a >> 8) << 4 | (b >> 8)))

    base[54:56] = (14850).to_bytes(2, "little")  # units of 10 kHz
    base[56:62] = pair(1920, 280) + pair(1080, 45)
    base[62:66] = bytes((88, 44, (4 << 4) | 5, 0))  # front porch and sync width
    base[66:69] = pair(480, 270)
    base[71] = 0x1E
    base[75] = 0xFC
    base[77:90] = b"Batocera FHD\n"
    base[93] = 0xFD  # vertical and horizontal limits, max clock 150 MHz
    base[95:108] = bytes((59, 61, 31, 68, 15, 0, 10)) + b" " * 6
    base[111] = 0x10  # dummy fourth descriptor
    base[126] = 1

    cta = bytearray(128)
    blocks = bytes((
        0x41, 16,  # VIC 16, native flag supplied by the detailed timing count
        0x67, 0x03, 0x0C, 0x00, 0x10, 0x00, 0, 33,  # HDMI VSDB, 1.0.0.0, 165 MHz TMDS
        0xE2, 0x00, 0x4A,  # selectable RGB quantization, underscan
    ))
    cta[:4] = bytes((2, 3, 4 + len(blocks), 0x81))  # one native DTD in the base block
    cta[4:4 + len(blocks)] = blocks
    for block in (base, cta):
        block[127] = -sum(block[:127]) & 255
    return bytes(base + cta)

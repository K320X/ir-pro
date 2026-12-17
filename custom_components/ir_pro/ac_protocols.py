"""AC variant descriptions. See docs/protocols.md for references and scope.

Retain the remote's own bytes outside known fields. The guide must reproduce
the captured bytes before it can synthesize another setting. Never invent
an off packet, guess a brand from a header or send a toggle as absolute power.
"""

from dataclasses import dataclass

from .ac_packets import Wire, read_pulses
from . import ac_extended as ext

FANS = ("low", "medium", "high", "speed_4", "speed_5")
MODES = ("cool", "heat", "auto", "dry", "fan")
HAIER_KEYS = {"on": 1, "mode": 2, "fan": 3, "up": 6, "down": 7, "swing": 13, "adjust": 2}
SAMSUNG_ON = Wire((3086, 8864), 586, 436, 1432, (7, 7, 7), 2886, (690, 17844))
SAMSUNG_ADJUST = Wire((3086, 8864), 586, 436, 1432, (7, 7), 2886, (690, 17844))


@dataclass(frozen=True)
class Variant:
    name: str
    wire: Wire
    bounds: tuple
    modes: tuple  # cool, heat, auto, dry, fan
    speeds: tuple  # ordered manual speeds
    automatic: int | None
    half: bool = False

    def fan_map(self, config):
        speeds = self.speeds
        count = config["count"]
        if len(speeds) == 5 and count == 3:
            speeds = speeds[::2]
        if len(speeds) != count or (config["automatic"] and self.automatic is None):
            return {}
        result = dict(zip(FANS, speeds))
        if config["automatic"]:
            result["auto"] = self.automatic
        return result


EXTENDED = ext.variants(Variant)
VARIANTS = {
    **EXTENDED,
    "gree64": Variant("Gree 64", Wire((9000, 4500), 620, 540, 1600, (4, 4), 19980, gree=True),
                      (16, 30), (1, 4, 0, 2, 3), (1, 2, 3), 0),
    "midea48": Variant("Midea 48", Wire((4480, 4480), 560, 560, 1680, (6, 6), 5600,
                                       msb=True, mirror="inverse"),
                       (17, 30), (0, 3, 2, 1, 4), (1, 2, 3), 0),
    "haier72": Variant("Haier 72", Wire((3000, 3000, 3000, 4300), 520, 650, 1650, (9,), msb=True),
                       (16, 30), (1, 3, 0, 2, 4), (3, 2, 1), 0),
    "electra104": Variant("AUX / Electra 104", Wire((9166, 4470), 646, 547, 1647, (13,)),
                          (16, 32), (1, 4, 0, 2, 6), (3, 2, 1), 5),
    "daikin280": Variant("Daikin 280", Wire((3650, 1623), 428, 428, 1280, (8, 8, 19), 29428,
                                            (428,) * 11 + (29428,)),
                         (10, 32), (3, 4, 0, 2, 6), (3, 4, 5, 6, 7), 10),
    "mitsubishi136": Variant("Mitsubishi Electric 136", Wire((3324, 1474), 467, 351, 1137, (17,)),
                             (17, 30), (1, 2, 3, 5, 0), (1, 2, 3), None),
    "mitsubishi144": Variant("Mitsubishi Electric 144",
                             Wire((3400, 1750), 450, 420, 1300, (18, 18), 15500, mirror="same"),
                             (16, 31), (3, 1, 4, 2, 7), (1, 2, 3, 4), 128, True),
    "tcl112": Variant("TCL 112", Wire((3000, 1650), 500, 325, 1050, (14,)),
                      (16, 31), (3, 1, 8, 2, 7), (2, 3, 5), 0, True),
    "panasonic216": Variant("Panasonic 216", Wire((3456, 1728), 432, 432, 1296, (8, 19), 10000),
                            (16, 30), (3, 4, 0, 2, 6), (3, 4, 5, 6, 7), 10),
    "samsung": Variant("Samsung 112/168", SAMSUNG_ON, (16, 30), (1, 4, 0, 2, 3), (2, 4, 5), 0),
}


def _reverse(value):
    return int(f"{value:08b}"[::-1], 2)


def _finish(key, frame):
    """Update only integrity bits. For decoding compare against the original."""
    b = bytearray(frame)
    if key in EXTENDED:
        return ext.finish(key, b)
    if key == "gree64":
        total = 10 + sum(v & 15 for v in b[:4]) + sum(v >> 4 for v in b[4:7])
        b[7] = (b[7] & 15) | ((total & 15) << 4)
    elif key == "midea48":
        b[5] = _reverse(-sum(map(_reverse, b[:5])) & 255)
    elif key == "mitsubishi136":
        b[11:] = bytes(v ^ 255 for v in b[5:11])
    elif key == "daikin280":
        for start, end in ((0, 7), (8, 15), (16, 34)):
            b[end] = sum(b[start:end]) & 255
    elif key == "samsung":
        for offset in range(0, len(b), 7):
            b[offset+1] &= 15
            b[offset+2] &= 240
            check = 255 - sum(v.bit_count() for v in b[offset:offset+7])
            b[offset+1] |= (check & 15) << 4
            b[offset+2] |= check >> 4
    else:
        b[-1] = (sum(b[:-1]) + (244 if key == "panasonic216" else 0)) & 255
    return bytes(b)


def wire_for(key, action):
    if action == "off" and key in ext.FUJITSU_OFF:
        return ext.FUJITSU_OFF[key]
    if key == "samsung" and action not in ("on", "off"):
        return SAMSUNG_ADJUST
    return VARIANTS[key].wire


def _signature(key, b):
    """Exclude unrelated messages, auxiliary commands, timers and toggle variants."""
    if key in EXTENDED:
        return ext.signature(key, b)
    if key == "gree64":
        return b[0] & 7 <= 4 and b[3] == 0x50 and not (b[1] & 128 or b[2] & 16)
    if key == "midea48":
        return b[0] == 0xa1 and not b[2] & 32 and b[3] & 126 == 126 and b[4] == 255
    if key == "haier72":
        return b[0] == 0xa5 and b[1] & 15 in (0, *HAIER_KEYS.values()) and not b[3] & 192
    if key == "electra104":
        return b[0] == 0xc3 and not (b[3] & 64 or b[5] & 192 or b[6] & 8 or b[11] & 17 == 17)
    if key == "daikin280":
        return (all(b[pos:pos+3] == b"\x11\xda\x27" for pos in (0, 8, 16))
                and b[4] == 0xc5 and b[12] == 0x42 and not b[21] & 6)
    if key == "mitsubishi136":
        return b[:5] == b"\x23\xcb\x26\x21\x00"
    if key == "mitsubishi144":
        return b[:5] == b"\x23\xcb\x26\x01\x00" and not (b[13] & 15 or b[15] & 32)
    if key == "tcl112":
        return (b[:5] == b"\x23\xcb\x26\x01\x00" and bool(b[12] & 128)
                and not (b[5] & 24 or b[6] & 32))
    if key == "panasonic216":
        return (b[:8] == b"\x02\x20\xe0\x04\x00\x00\x00\x06" and b[8:13] == b[:5]
                and b[23] in (1, 0x80, 0x81) and not (b[13] & 6 or b[21] & 16))
    if key == "samsung":
        return (b[0] == 2 and b[-7] == 1 and b[6] & 48 == b[-1] & 48 in (0, 48)
                and not (b[5] & 16 or b[-4] & 142 or b[-3] & 2 or b[-1] & 4)
                and (len(b) == 14 or b[7:14] == b"\x01\xd2\x0f\x00\x00\x00\x00"))
    return False


def valid(key, b):
    return (len(b) == VARIANTS[key].wire.length or (key == "samsung" and len(b) == 14)
            or key in ext.FUJITSU_OFF and len(b) == ext.FUJITSU_OFF[key].length
            ) and _signature(key, b) and _finish(key, b) == b


def identify(code, *, off_for=None):
    """Accept only a single unambiguous layout with its own integrity check."""
    pulses = read_pulses(code)
    if not pulses:
        return None
    if off_for in ext.FUJITSU_OFF:
        # Fujitsu shares the short OFF packet across several long layouts.
        frame = ext.FUJITSU_OFF[off_for].decode(pulses)
        if frame and valid(off_for, frame):
            return off_for, frame
        return None
    matches = []
    for key, variant in VARIANTS.items():
        wire = variant.wire
        frame = wire.decode(pulses)
        if frame is None and key == "samsung":
            frame = SAMSUNG_ADJUST.decode(pulses)
        if frame is not None and valid(key, frame):
            matches.append((key, frame))
    return matches[0] if len(matches) == 1 else None


# Every slice is (byte index, mask, shift). Negative indexes count from the
# end, so Samsung's optional middle section cannot change the field offsets.
# The vane values themselves are measured, never inferred from their order.
_VANES = {
    **ext.VANES,
    "gree64": ((0, 64, 0), (4, 15, 0)),
    "haier72": ((2, 192, 6),),
    "electra104": ((1, 7, 0),),
    "daikin280": ((24, 15, 0),),
    "mitsubishi136": ((7, 240, 4),),
    "mitsubishi144": ((9, 120, 3),),
    "tcl112": ((8, 56, 3),),
    "panasonic216": ((16, 15, 0),),
    "samsung": ((-5, 112, 4),),
}


def vane(key, frame):
    return sum((frame[i] & mask) >> shift for i, mask, shift in _VANES.get(key, ()))


def power(key, b):
    if key in EXTENDED:
        return ext.power(key, b)
    if key == "haier72":
        return bool(b[1] & 15)
    index, mask = {
        "gree64": (0, 8), "midea48": (1, 128), "electra104": (9, 32),
        "daikin280": (21, 1), "mitsubishi136": (5, 64), "mitsubishi144": (5, 32),
        "tcl112": (5, 4), "panasonic216": (13, 1), "samsung": (6, 48),
    }[key]
    return bool(b[index] & mask)


def encode_state(key, template, action, mode, temp, fan, swing):
    """Patch a validated *on* or *adjust* template, retaining device options."""
    b = bytearray(template)
    value = VARIANTS[key].modes[MODES.index(mode)]
    degrees = int(temp)
    half = int(temp != degrees)
    if key in EXTENDED:
        ext.patch(key, b, action, mode, value, temp, fan, swing)
    elif key == "gree64":
        b[0] = (b[0] & 200) | value | (fan << 4)
        b[1] = (b[1] & 240) | (degrees - 16)
    elif key == "midea48":
        b[1] = (b[1] & 224) | (fan << 3) | value
        b[2] = (b[2] & 224) | (degrees - 17)
    elif key == "haier72":
        b[1] = ((degrees - 16) << 4) | HAIER_KEYS[action]
        b[5] = (b[5] & 63) | (fan << 6)
        b[6] = (b[6] & 31) | (value << 5)
    elif key == "electra104":
        b[1] = (b[1] & 7) | ((degrees - 8) << 3)
        b[4] = (b[4] & 31) | (fan << 5)
        b[6] = (b[6] & 31) | (value << 5)
    elif key == "daikin280":
        b[21] = (b[21] & 143) | (value << 4)
        b[22] = degrees * 2
        b[24] = (b[24] & 15) | (fan << 4)
    elif key == "mitsubishi136":
        b[6] = (b[6] & 8) | ((degrees - 16) << 4) | value
        b[7] = (b[7] & 249) | (fan << 1)
    elif key == "mitsubishi144":
        b[6] = (b[6] & 199) | (value << 3)
        b[7] = (b[7] & 224) | (degrees - 16) | (half << 4)
        b[8] = (b[8] & 240) | {"cool": 6, "heat": 0, "dry": 2, "fan": 7, "auto": 0}[mode]
        b[9] = (b[9] & 120) | fan
    elif key == "tcl112":
        b[6] = (b[6] & 240) | value
        b[7] = (b[7] & 240) | (31 - degrees)
        b[8] = (b[8] & 248) | fan
        b[12] = (b[12] & 223) | (half << 5)
    elif key == "panasonic216":
        b[13] = (b[13] & 143) | (value << 4)
        b[14] = (b[14] & 193) | (degrees << 1)
        b[16] = (b[16] & 15) | (fan << 4)
    elif key == "samsung":
        b[-3] = (b[-3] & 15) | ((degrees - 16) << 4)
        b[-2] = (b[-2] & 129) | (value << 4) | (fan << 1)
    for i, mask, shift in _VANES.get(key, ()):
        b[i] = (b[i] & ~mask) | ((swing << shift) & mask)
    return _finish(key, b)

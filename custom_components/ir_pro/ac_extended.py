"""Additional climate layouts for the new-device wizard, in wire byte order.

See docs/protocols.md for the reference implementations. These layouts
describe specific packet families, never an entire brand. A power *key*
is different from an absolute ON bit, especially on the DG11 remotes.
"""

from functools import reduce
from operator import xor

from .ac_packets import Wire, write_pulses, _close
from . import protocol_lg as lg


class _ClassicLG:
    """The classic 28-bit, MSB-first header differs from the LG2 header."""

    length = 4

    def decode(self, pulses):
        if not pulses or len(pulses) != 59 or not _close(pulses[0], 8500) or not _close(pulses[1], 4250):
            return None
        if not all(_close(mark, 550) for mark in pulses[2::2]):
            return None
        word = 0
        for space in pulses[3::2]:
            if not (_close(space, 550) or _close(space, 1600)):
                return None
            word = (word << 1) | int(space > 1000)
        if word >> 20 == 0x88 and lg.checksum(word) == word & 15:
            return word.to_bytes(4, "big")
        return None

    def encode(self, frame):
        word = int.from_bytes(frame, "big")
        pulses = [8500, 4250]
        for bit in range(27, -1, -1):
            pulses.extend((550, 1600 if word & (1 << bit) else 550))
        return write_pulses([*pulses, 550])


def _fujitsu(length):
    return Wire((3324, 1574), 448, 390, 1182, (length,))


def _haier(length):
    return Wire((3000, 3000, 3000, 4300), 520, 650, 1650, (length,), msb=True)


def _heavy(length):
    return Wire((3140, 1630), 370, 1220, 420, (length,))


FUJITSU_OFF = {"fujitsu120": _fujitsu(6), "fujitsu128": _fujitsu(7), "fujitsu31": _fujitsu(7)}
TOGGLE_POWER = {"kelon48", "kelon168", "whirlpool168", "whirlpool191"}
DG11 = TOGGLE_POWER - {"kelon48"}
COOLIX = ("coolix", "coolix_repeat")
TOSHIBA = ("toshiba72", "toshiba72_repeat")
HAIER = ("haier112", "haier160", "haier176")
HITACHI = ("hitachi264", "hitachi344", "hitachi424")
COOLIX_TEMPS = (0, 1, 3, 2, 6, 7, 5, 4, 12, 13, 9, 8, 10, 11)
COOLIX_OFF = bytes.fromhex("b24d7b84e01f")
SHARED_SWING = ("midea48", "lg28", *TOSHIBA, *COOLIX, *FUJITSU_OFF)
_DAIKIN = ((10, 32), (3, 4, 0, 2, 6), (3, 4, 5, 6, 7), 10)
_FUJITSU = ((16, 30), (1, 4, 0, 2, 3), (3, 2, 1), 0, True)
_HAIER = ((16, 30), (1, 4, 0, 2, 6), (3, 2, 1), 5)
_COOLIX = ((17, 30), (0, 3, 2, 1, 1), (4, 2, 1), 5)
_TOSHIBA = ((17, 30), (1, 3, 0, 2, 4), (2, 3, 4, 5, 6), 0)
_HITACHI = ((16, 32), (3, 6, None, 5, 1), (1, 2, 3, 4, 6), 5)
_DG11 = Wire((8950, 4484), 597, 533, 1649, (6, 8, 7), 7920, header_once=True)
_DG11_MODES = (2, 0, 1, 3, 4)


def variants(variant):
    """The mode tuple is in cool, heat, auto, dry, fan order."""
    return {
        "heavy88": variant("Mitsubishi Heavy 88", _heavy(11), (17, 31), (1, 4, 0, 2, 3), (2, 3, 4), 0),
        "heavy152": variant("Mitsubishi Heavy 152", _heavy(19), (17, 31), (1, 4, 0, 2, 3), (1, 2, 3, 4), 0),
        "mitsubishi112": variant("Mitsubishi Electric 112", Wire((3450, 1696), 450, 385, 1250, (14,)),
                                 (16, 31), (3, 1, 7, 2, None), (2, 3, 5, 0), None),
        "carrier64": variant("Carrier 64", Wire((8940, 4556), 503, 615, 1736, (8,)),
                             (16, 30), (2, 1, None, None, 3), (1, 2, 3), 0),
        "toshiba72": variant("Toshiba 72", Wire((4400, 4300), 580, 490, 1600, (9,), msb=True), *_TOSHIBA),
        "toshiba72_repeat": variant("Toshiba 72 × 2", Wire((4400, 4300), 580, 490, 1600, (9, 9), 7400,
                                                          msb=True, mirror="same"), *_TOSHIBA),
        "haier112": variant("Haier YR-W02", _haier(14), *_HAIER),
        "haier160": variant("Haier 160", _haier(20), *_HAIER),
        "haier176": variant("Haier 176", _haier(22), *_HAIER),
        "daikin152": variant("Daikin 152", Wire((3492, 1718), 433, 433, 1529, (19,),
                                               preamble=(433,) * 11 + (25182,)), *_DAIKIN),
        "daikin160": variant("Daikin 160", Wire((5000, 2145), 342, 700, 1786, (7, 13), 29650), *_DAIKIN),
        "daikin216": variant("Daikin 216", Wire((3440, 1750), 420, 450, 1300, (8, 19), 29650), *_DAIKIN),
        "fujitsu120": variant("Fujitsu / General 120", _fujitsu(15), *_FUJITSU),
        "fujitsu128": variant("Fujitsu / General 128", _fujitsu(16), *_FUJITSU),
        "fujitsu31": variant("Fujitsu / General ARREW4E", _fujitsu(16), *_FUJITSU),
        "coolix": variant("Coolix 24", Wire((4692, 4416), 552, 552, 1656, (6,), msb=True), *_COOLIX),
        "coolix_repeat": variant("Coolix 24 × 2", Wire((4692, 4416), 552, 552, 1656, (6, 6), 5244,
                                                     msb=True, mirror="same"), *_COOLIX),
        "kelvinator128": variant("Kelvinator 128", Wire((9010, 4505), 680, 510, 1530, (4, 4, 4, 4),
                                                        19975, gree=True),
                                 (16, 30), (1, 4, 0, 2, 3), (1, 2, 3, 4, 5), 0),
        "kelon48": variant("Hisense / Kelon 48", Wire((9000, 4600), 560, 600, 1680, (6,)),
                           (18, 32), _DG11_MODES, (3, 2, 1), 0),
        "kelon168": variant("Hisense / Kelon 168", Wire((9000, 4600), 560, 600, 1680, (6, 8, 7),
                                                       8000, header_once=True),
                            (16, 31), _DG11_MODES, (3, 7, 2, 5, 1), 0),
        "whirlpool168": variant("Whirlpool DG11J1-3A/04", _DG11, (18, 32), _DG11_MODES, (3, 2, 1), 0),
        "whirlpool191": variant("Whirlpool DG11J1-91", _DG11, (16, 30), _DG11_MODES, (3, 2, 1), 0),
        "hitachi264": variant("Hitachi 264", Wire((3300, 1700), 400, 500, 1250, (33,)),
                              (16, 32), _HITACHI[1], (1, 3, 4), 5),
        "hitachi344": variant("Hitachi 344", Wire((3300, 1700), 400, 500, 1250, (43,)), *_HITACHI),
        "hitachi424": variant("Hitachi 424", Wire((3416, 1604), 463, 372, 1208, (53,),
                                                 preamble=(29784, 49290)), *_HITACHI),
        "sharp104": variant("Sharp A907", Wire((3800, 1900), 470, 500, 1400, (13,)),
                            (15, 30), (2, 1, 0, 3, None), (4, 3, 5, 7), 2),
        "lg28": variant("LG 28", _ClassicLG(), (16, 30), (0, 4, 3, 1, 2), (0, 2, 4), 5),
    }


VANES = {
    "heavy88": ((5, 2, 1), (7, 24, 2)),
    "heavy152": ((11, 224, 5),),
    "mitsubishi112": ((8, 56, 3),),
    "carrier64": ((3, 32, 5),),
    "kelvinator128": ((0, 64, 0), (4, 15, 0)),
    "daikin152": ((8, 15, 0),),
    "daikin160": ((13, 240, 4),),
    "daikin216": ((16, 15, 0),),
    "hitachi344": ((37, 32, 5),),
    "sharp104": ((8, 7, 0),),
    "fujitsu128": ((10, 16, 4),),
    "fujitsu31": ((10, 16, 4),),
    **{key: ((1, 15, 0),) for key in HAIER},
    **{key: ((2, 128, 7),) for key in DG11},
}

_POWER = {
    "heavy88": (9, 8), "heavy152": (5, 8), "mitsubishi112": (5, 4), "carrier64": (4, 16),
    "daikin152": (5, 1), "daikin160": (12, 1), "daikin216": (13, 1), "kelvinator128": (0, 8),
    **{key: (4, 64) for key in HAIER},
    **{key: (27, 16) for key in HITACHI},
}


def power(key, b):
    """Whether a frame is a live climate command. Toggle keys need a plan."""
    if key in FUJITSU_OFF:
        return len(b) > 7
    if key in COOLIX:
        return b != COOLIX_OFF
    if key in TOSHIBA:
        return b[6] & 7 != 7
    if key == "lg28":
        return int.from_bytes(b, "big") != lg.OFF
    if key == "sharp104":
        return b[5] >> 4 in (1, 3)
    if key in TOGGLE_POWER:
        return not b[2] & 4
    index, mask = _POWER[key]
    return bool(b[index] & mask)


def finish(key, b):
    """Rebuild integrity bytes after all bit fields including vanes have changed."""
    if key in HITACHI or key in ("heavy88", "heavy152"):
        b[4::2] = bytes(v ^ 255 for v in b[3::2])
    elif key in TOSHIBA:
        b[-1] = reduce(xor, b[:-1])
    elif key in COOLIX:
        b[1::2] = bytes(v ^ 255 for v in b[::2])
    elif key in HAIER:
        b[13] = sum(b[:13]) & 255
        if len(b) > 14:
            b[-1] = sum(b[14:-1]) & 255
    elif key in FUJITSU_OFF:
        if len(b) == 7:
            b[6] = 255 ^ b[5]
        elif len(b) > 7:
            b[-1] = (155 - sum(b[:-1]) if len(b) == 15 else -sum(b[7:-1])) & 255
    elif key == "carrier64":
        total = (b[2] >> 4) + sum((n & 15) + (n >> 4) for n in b[3:])
        b[2] = (b[2] & 240) | (total & 15)
    elif key in ("daikin160", "daikin216"):
        split = 7 if key == "daikin160" else 8
        b[split-1] = sum(b[:split-1]) & 255
        b[-1] = sum(b[split:-1]) & 255
    elif key == "sharp104":
        check = reduce(xor, b[:-1]) ^ (b[-1] & 15)
        b[-1] = (b[-1] & 15) | (((check >> 4) ^ check) & 15) << 4
    elif key == "kelvinator128":
        for start in (0, 8):
            part = b[start:start+7]
            check = 10 + sum(x & 15 for x in part[:4]) + sum(x >> 4 for x in part[4:])
            b[start+7] = (b[start+7] & 15) | ((check & 15) << 4)
    elif key in DG11:
        # DG11R2 includes byte 12 in the first block (see the 343-pulse
        # real capture in the reference tests). Whirlpool reserves it.
        b[13] = reduce(xor, b[2:13] if key == "kelon168" else b[2:12])
        b[20] = reduce(xor, b[14:20])
    elif key == "lg28":
        b[-1] = (b[-1] & 240) | lg.checksum(int.from_bytes(b, "big"))
    elif key != "kelon48":
        b[-1] = sum(b[:-1]) & 255
    return bytes(b)


def signature(key, b):
    """Match fixed fields, reject special modes and prevent overlapping matches."""
    if key == "heavy88":
        return b[:5] == b"\xad\x51\x3c\xd9\x26" and not b[5] & 32 and b[7] >> 5 in (0, 2, 3, 4)
    if key == "heavy152":
        return b[:5] == b"\xad\x51\x3c\xe5\x1a" and b[9] & 15 <= 4 and not (b[5] & 32 or b[15] & 192)
    if key == "mitsubishi112":
        return (b[:5] == b"\x23\xcb\x26\x01\x00" and not b[12] & 128
                and b[6] & 15 in (1, 2, 3, 7) and b[8] & 7 in (0, 2, 3, 5))
    if key == "carrier64":
        return b[:2] == b"\x84\x55" and not b[4] & 224 and b[2] & 48 != 0
    if key in TOSHIBA:
        return (b[:2] == b"\xf2\x0d" and b[2] in (3, 19) and b[3] == b[2] ^ 255 and b[4] == 1
                and b[6] & 7 in (0, 1, 2, 3, 4, 7) and b[5] & 7 in (0, 1, 2))
    if key in HAIER:
        return (b[0] in (0xa6, 0x59) and not (b[3] & 224 or b[6] & 192 or b[8] & 128
                or b[10] & 48 or b[12] & 32) and b[12] & 31 in (0, 1, 2, 4, 5, 6)
                and (len(b) == 14 or b[14] == (181 if len(b) == 20 else 183)))
    if key in FUJITSU_OFF:
        if b[:2] != b"\x14\x63" or b[2] & 207 or b[3:5] != b"\x10\x10":
            return False
        if len(b) <= 7:
            return b[5] == 2
        expected = {"fujitsu120": b"\xfc\x08\x30", "fujitsu128": b"\xfe\x09\x30",
                    "fujitsu31": b"\xfe\x09\x31"}[key]
        return b[5:8] == expected and not (b[8] & 2 or b[9] & 56 or any(b[11:14]))
    if key == "daikin152":
        return b[:3] == b"\x11\xda\x27" and b[15] == 197 and not (b[5] & 6 or b[13] & 33)
    if key in ("daikin160", "daikin216"):
        offset = 7 if key == "daikin160" else 8
        return (b[:4] == b"\x11\xda\x27\xf0" and b[offset:offset+3] == b[:3]
                and not b[offset+5] & 6 and (len(b) == 20 or not b[21] & 1))
    if key in HITACHI:
        return (b[:9] == b"\x01\x10\x00\x40\xbf\xff\x00\xcc\x33"
                and b[11] in (19, 66, 67, 68, 129) and b[25] & 15 in (1, 3, 5, 6))
    if key in COOLIX:
        return b == COOLIX_OFF or (b[0] == 178 and b[2] & 31 == 31 and not b[4] & 3
                                   and b[2] >> 5 in (0, 1, 2, 4, 5))
    if key == "kelvinator128":
        return (b[0:3] == b[8:11] and b[3] == 80 and b[11] == 112 and b[0] & 7 <= 4
                and not (b[0] & 128 or b[2] & 16 or b[12] & 129))
    if key == "kelon48":
        return (b[:2] == b"\x83\x06" and not (b[2] & 248 or b[3] & 8 or b[4] & 127 or b[5])
                and b[3] & 7 <= 4)
    if key in DG11:
        model = {"kelon168": (40, 56), "whirlpool168": (0,), "whirlpool191": (8,)}[key]
        return (b[:2] == b"\x83\x06" and b[18] in model and b[3] & 7 <= 4
                and not (b[2] & 8 or b[5] & 144 or b[7] & 128 or b[9] & 128)
                and b[15] in (0, 1, 2, 6, 7, 13, 17, 23)
                and bool(b[2] & 128) == bool(b[8] & 64))
    if key == "sharp104":
        return (b[:4] == b"\xaa\x5a\xcf\x10" and b[5] >> 4 in (1, 2, 3)
                and b[10] in (0, 4, 5, 6) and not (b[6] & 8 or b[7] & 128 or b[11] & 16)
                and b[8] & 7 != 7)
    if key == "lg28":
        word = int.from_bytes(b, "big")
        return word == lg.OFF or word >> 16 == 0x880 and (word >> 12) & 7 <= 4
    return False


def patch(key, b, action, mode, value, temp, fan, swing):
    """Given a known template, change only documented fields and key codes."""
    degrees = int(temp)
    if key == "heavy88":
        b[7] = (b[7] & 31) | (fan << 5)
        b[9] = (b[9] & 8) | value | ((degrees - 17) << 4)
    elif key == "heavy152":
        b[5] = (b[5] & 248) | value
        b[7] = (b[7] & 240) | (degrees - 17)
        b[9] = (b[9] & 240) | fan
    elif key == "mitsubishi112":
        b[6] = (b[6] & 248) | value
        b[7] = (b[7] & 240) | (31 - degrees)
        b[8] = (b[8] & 248) | fan
    elif key == "carrier64":
        b[2] = (value << 4) | (fan << 6)
        b[3] = (b[3] & 240) | (degrees - 16)
    elif key in TOSHIBA:
        b[5] = (b[5] & 15) | ((degrees - 17) << 4)
        b[6] = (b[6] & 24) | (fan << 5) | value
    elif key in HAIER:
        b[1] = (degrees - 16) << 4
        b[5] = (b[5] & 31) | (fan << 5)
        b[7] = (b[7] & 31) | (value << 5)
        b[12] = (b[12] & 224) | {"up": 0, "down": 1, "swing": 2, "fan": 4, "on": 5}.get(action, 6)
        if key == "haier160":
            b[4] = (b[4] & 127) | (128 if mode == "heat" else 0)
            b[16] = (b[16] & 31) | ((fan if fan != 5 else 0) << 5)
        elif key == "haier176":
            b[16] = (b[16] & 63) | ((fan if fan != 5 else 0) << 6)
    elif key in FUJITSU_OFF:
        b[8] = int((temp - 8) * 8 if key == "fujitsu31" else (temp - 16) * 16) | int(action == "on")
        b[9] = (b[9] & 248) | value
        b[10] = (b[10] & 248) | fan
    elif key == "daikin160":
        b[12] = (b[12] & 143) | (value << 4)
        b[16] = (b[16] & 129) | ((degrees - 10) << 1)
        b[17] = (b[17] & 240) | fan
    elif key in ("daikin152", "daikin216"):
        pos = 5 if key == "daikin152" else 13
        if key == "daikin152":
            degrees = {"dry": 18, "fan": 96}.get(mode, degrees)
        b[pos] = (b[pos] & 143) | (value << 4)
        b[pos+1] = (b[pos+1] & 1) | (degrees << 1)
        b[pos+3] = (b[pos+3] & 15) | (fan << 4)
    elif key in HITACHI:
        b[11] = {"up": 68, "down": 67, "fan": 66}.get(action, 19)
        if action == "swing" and swing:
            b[11] = 129
        b[13] = (b[13] & 3) | ((27 if mode == "fan" else degrees) << 2)
        b[25] = value | (fan << 4)
        if key != "hitachi264":
            b[9] = {1: 152, 6: 169}.get(fan, 146)
            b[29] = 48 if fan == 6 else 0
    elif key in COOLIX:
        if fan == 5 and mode in ("auto", "dry"):
            fan = 0
        b[2] = 31 | (fan << 5)
        b[4] = ((14 if mode == "fan" else COOLIX_TEMPS[degrees-17]) << 4) | (value << 2)
    elif key == "kelvinator128":
        b[0] = (b[0] & 136) | value | (min(3, fan) << 4) | (swing & 64)
        b[1] = (b[1] & 240) | ((25 if mode in ("auto", "dry") else degrees) - 16)
        if mode not in ("cool", "dry"):
            b[2] &= 127
        b[8:11] = b[:3]
        b[14] = (b[14] & 143) | (fan << 4)
    elif key in TOGGLE_POWER:
        # Never put a power toggle in an adjustment, including an automation.
        b[2] = (b[2] & 248) | (fan & 3) | (4 if action == "on" else 0)
        if key == "kelon48":
            degrees = {"dry": 25, "fan": 25, "auto": 26}.get(mode, degrees)
            b[4] = 128 if mode == "auto" else 0
        else:
            if key == "kelon168":
                b[16] = (b[16] & 253) | ((fan & 4) >> 1)
                b[18] |= 16
            b[8] = (b[8] & 191) | (swing << 6)
            b[15] = {"on": 1, "up": 2, "down": 2, "swing": 7, "fan": 17}.get(action, 6)
            if mode == "auto" and b[15] == 6:
                b[15] = 13 if key == "kelon168" else 23
        offset = 16 if key in ("kelon168", "whirlpool191") else 18
        b[3] = ((degrees - offset) << 4) | value
    elif key == "sharp104":
        b[4] = 0 if mode in ("auto", "dry") else 192 | (degrees - 15)
        b[5] = (b[5] & 15) | (16 if action == "on" else 48)
        b[6] = (b[6] & 132) | (fan << 4) | value
        b[10] = {"up": 4, "down": 4, "fan": 5, "swing": 6}.get(action, 0)
    elif key == "lg28":
        target = 0 if mode in ("fan", "dry") else degrees - 15
        b[2] = (0 if action == "on" else 128) | (value << 4) | target
        b[3] = fan << 4


def restrictions(key, mode, low, high, fans):
    """Drop invalid combinations before generating an entity or a selector."""
    if key == "daikin152" and mode != "heat":
        low = max(low, 18)
    fixed = {}
    if key in TOGGLE_POWER:
        fixed["auto"] = 26 if key == "kelon48" else 23
    if (key in TOGGLE_POWER or key == "sharp104") and mode in ("auto", "dry"):
        fans = [f for f in fans if f == "auto"]
    if key == "kelvinator128":
        fixed["auto"] = 25
    if key in HITACHI:
        if mode == "fan":
            fans = [f for f in fans if f != "auto"]
        if mode == "dry":
            fans = [f for f in fans if f in ("auto", "low") or
                    (key != "hitachi264" and len(fans) == 6 and f == "medium")]
    if mode in fixed:
        low, high = max(low, fixed[mode]), min(high, fixed[mode])
    return low, high, fans

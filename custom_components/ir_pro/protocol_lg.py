"""Strict LG2 28-bit AC frames, using Broadlink's IR packet format.

Reference for the command fields and checksum: ESPHome climate_ir_lg.
This module is pure. A manufacturer's name is never evidence of a match.
"""

from base64 import b64decode, b64encode

MODES = {"cool": 0, "dry": 1, "fan": 2, "auto": 3, "heat": 4}
FAN_VALUES = ("low", "medium", "high", "speed_4", "speed_5")
FAN_CODES = {3: (0, 2, 4), 5: (0, 9, 2, 10, 4)}
OFF = 0x88C0051


def checksum(word: int) -> int:
    return sum((word >> shift) & 15 for shift in range(4, 28, 4)) & 15


def climate_word(state: dict, intent: str, config: dict) -> int | None:
    """Never infer power-on from the fact that the requested state is on."""
    if intent == "off":
        return OFF if not state["power"] else None
    if intent not in ("on", "adjust") or not state["power"]:
        return None
    mode, fan = state["mode"], state["fan"]
    codes = FAN_CODES.get(config["count"])
    if not codes or mode not in MODES:
        return None
    if fan == "auto" and config["automatic"]:
        speed = 5
    elif fan in FAN_VALUES[:len(codes)]:
        speed = codes[FAN_VALUES.index(fan)]
    else:
        return None
    rule = config["limits"][mode]
    temperature = 0
    if mode in ("cool", "heat", "auto"):
        target = state["temperature"]
        if (rule["step"] != 1 or not 16 <= target <= 30 or int(target) != target
                or not rule["low"] <= target <= rule["high"]):
            return None
        temperature = int(target) - 15
    elif rule["step"]:
        return None
    action = MODES[mode] | (8 if intent == "adjust" else 0)
    word = 0x8800000 | (action << 12) | (temperature << 8) | (speed << 4)
    return word | checksum(word)


def encode(word: int) -> str:
    """One frame, no repeats. The durations are in Broadlink ticks."""
    payload = bytearray((96, 0, 1, 56))
    for bit in range(27, -1, -1):
        payload.extend((16, 51 if word & (1 << bit) else 18))
    payload.extend((16, 0, 13, 5))
    packet = bytes((0x26, 0)) + len(payload).to_bytes(2, "little") + payload
    return b64encode(packet).decode("ascii")


def decode(code: str) -> int | None:
    """Reject other protocols, repeats, extra frames, corrupt words and RF."""
    if not isinstance(code, str) or not 90 <= len(code) <= 128:
        return None
    try:
        packet = b64decode(code, validate=True)
    except ValueError:
        return None
    if (len(packet) < 68 or packet[:4] != bytes((38, 0, 64, 0))
            or any(packet[68:]) or packet[65:68] != bytes((0, 13, 5))
            or not 84 <= packet[4] <= 113 or packet[5] != 0
            or not 285 <= int.from_bytes(packet[6:8], "big") <= 345
            or not 10 <= packet[64] <= 24):
        return None
    word = 0
    for i in range(8, 64, 2):
        mark, gap = packet[i:i+2]
        if not 10 <= mark <= 24 or not (10 <= gap <= 27 or 38 <= gap <= 66):
            return None
        word = word << 1 | int(gap >= 38)
    return word if word >> 20 == 0x88 and word & 15 == checksum(word) else None

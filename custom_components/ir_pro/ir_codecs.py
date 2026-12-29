"""Convert only complete IR frames. All transports share ir_signals validation."""

from base64 import b64decode, b64encode
import json
import re
import struct

from . import ir_signals

_XIAOMI_HEADER = struct.Struct("<HH16I")
_XIAOMI_MAGIC = 0xA567
_TASMOTA_TOKEN = re.compile(r"[+-][0-9]{1,6}|[A-Za-z]")


def _binary(code):
    if not isinstance(code, str) or not 1 <= len(code) <= 12_000:
        raise ValueError("Invalid IR code")
    return b64decode(code, validate=True)


def _check_tuya(data):
    """Some LocalTuya versions route base64-encoded JSON to the RF transmitter."""
    if len(data) % 2 or not 6 <= len(data) <= 8192:
        raise ValueError("Invalid Tuya IR data")
    try:
        json.loads(data)
    except ValueError:
        return  # Binary pulse lengths may also start with a '{' or '[' byte.
    except RecursionError:
        pass
    raise ValueError("Unexpected Tuya JSON payload")


def tuya_capture(code):
    """Tuya's local study format is a list of little-endian 16-bit durations."""
    if isinstance(code, str) and len(code) % 4 == 1 and code.startswith("1"):
        code = code[1:]
    data = _binary(code)
    _check_tuya(data)
    return ir_signals.capture([item[0] for item in struct.iter_unpack("<H", data)], None)


def tuya_payload(command):
    timings, frequency = ir_signals.decode(command)
    if frequency != ir_signals.DEFAULT_HZ or max(map(abs, timings)) > 65535:
        raise ValueError("Unsupported Tuya IR frame")
    if len(timings) % 2:
        timings.append(-5000)
    data = struct.pack(f"<{len(timings)}H", *map(abs, timings))
    _check_tuya(data)
    return b64encode(data).decode("ascii")


def xiaomi_capture(code):
    """ChuangmiIrSignal packs mark and space indexes in the low and high nibble."""
    data = _binary(code)
    if len(data) < _XIAOMI_HEADER.size:
        raise ValueError("Missing Xiaomi IR header")
    magic, count, *table = _XIAOMI_HEADER.unpack_from(data)
    marks = data[_XIAOMI_HEADER.size:]
    if magic != _XIAOMI_MAGIC or not 3 <= count <= 4096 or len(marks) != (count + 1) // 2:
        raise ValueError("Invalid Xiaomi IR data")
    timings = [table[(marks[i // 2] >> (4 * (i % 2))) & 15] for i in range(count)]
    return ir_signals.capture(timings, None)


def xiaomi_payload(command):
    """Honor the sixteen timing slots. Never silently truncate a longer alphabet."""
    timings, frequency = ir_signals.decode(command)
    if timings[-1] < 0:
        timings.pop()  # terminal idle is implicit in ChuangmiIrSignal
    durations = list(map(abs, timings))
    table = sorted(set(durations))
    if len(table) > 16:
        # Other receivers often measure slightly different values for one pulse.
        # Tolerate at most 5% jitter within a cluster, with an absolute 40 µs cap.
        groups = []
        for value in table:
            if not groups or value - groups[-1][0] > min(40, groups[-1][0] // 20):
                groups.append([])
            groups[-1].append(value)
        if len(groups) > 16:
            raise ValueError("Too many Xiaomi IR durations")
        table = [(group[0] + group[-1]) // 2 for group in groups]
        indexes = {value: i for i, group in enumerate(groups) for value in group}
    else:
        indexes = {value: i for i, value in enumerate(table)}
    header = _XIAOMI_HEADER.pack(_XIAOMI_MAGIC, len(durations), *table, *([0] * (16 - len(table))))
    pairs = bytearray((len(durations) + 1) // 2)
    for i, duration in enumerate(durations):
        pairs[i // 2] |= indexes[duration] << (4 * (i % 2))
    return b64encode(header + pairs).decode("ascii"), frequency


def _expand_tasmota(raw):
    """Tasmota-IR uses letters for the first 26 distinct pulse lengths."""
    timings, table = [], []
    pos = 0
    while pos < len(raw):
        token = _TASMOTA_TOKEN.match(raw, pos)
        if not token or len(timings) >= 4096:
            raise ValueError("Invalid Tasmota raw data")
        value = token[0]
        if value[0] in "+-":
            delta = int(value)
            if len(table) < 26:
                table.append(abs(delta))
        else:
            index = ord(value.upper()) - ord("A")
            if index >= len(table):
                raise ValueError("Unknown Tasmota timing")
            delta = table[index] if value.isupper() else -table[index]
        if (delta < 0) != bool(len(timings) % 2):
            raise ValueError("Invalid Tasmota edge")
        timings.append(delta)
        pos = token.end()
    return timings


def tasmota_capture(frame):
    raw, info = frame.get("RawData"), frame.get("RawDataInfo")
    if isinstance(raw, str):
        raw = _expand_tasmota(raw)
    if (not isinstance(raw, list) or not isinstance(info, list) or len(info) != 3
            or any(type(value) is not int for value in info)
            or info != [len(raw), len(raw), 0]):
        raise ValueError("Incomplete Tasmota frame")
    return ir_signals.capture(raw, None)


def tasmota_payload(command):
    """Compact IRSend syntax keeps long AC frames within MQTT packet limits."""
    timings, frequency = ir_signals.decode(command)
    if frequency > 65535 or max(map(abs, timings)) > 65535:
        raise ValueError("Unsupported Tasmota IR frame")
    table, parts = {}, []
    for delta in timings:
        length = abs(delta)
        if letter := table.get(length):
            parts.append(letter if delta > 0 else letter.lower())
        else:
            parts.append(f"{delta:+d}")
            if len(table) < 26:
                table[length] = chr(ord("A") + len(table))
    return f"{frequency}," + "".join(parts)

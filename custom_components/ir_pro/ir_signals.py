"""Private IR formats. Native captures keep their original microsecond timings."""

from base64 import b64decode
import json

from .ac_packets import write_pulses

DEFAULT_HZ = 38_000
RAW = "raw:"
PACKET = "b64:"


def _validate(timings, frequency):
    # Reject noise, RF and unbounded or ambiguous data before storing/sending.
    if (type(frequency) is not int or not 20_000 <= frequency <= 100_000
            or not isinstance(timings, list) or not 3 <= len(timings) <= 4096
            or any(type(t) is not int or not 20 <= abs(t) <= 1_000_000 for t in timings)
            or sum(map(abs, timings)) > 2_000_000):
        raise ValueError("Invalid IR frame")
    if all(t > 0 for t in timings):
        # Some receivers provide alternating unsigned durations, mark first.
        timings = [t if i % 2 == 0 else -t for i, t in enumerate(timings)]
    if any((t < 0) != bool(i % 2) for i, t in enumerate(timings)):
        raise ValueError("Invalid mark/space sequence")
    return timings, frequency


def capture(timings, modulation):
    """Make a bounded, self-contained command. Do not retain the event object."""
    timings, frequency = _validate(timings, DEFAULT_HZ if modulation is None else modulation)
    return RAW + json.dumps([frequency, timings], separators=(",", ":"))


def decode(command):
    """Read our raw commands or single IR packets, including short non-AC keys."""
    if command.startswith(RAW) and len(command) <= 40_000:
        data = json.loads(command[len(RAW):])
        if not isinstance(data, list) or len(data) != 2:
            raise ValueError("Invalid raw IR command")
        return _validate(data[1], data[0])
    if not command.startswith(PACKET) or len(command) > 16_388:
        raise ValueError("Not a portable IR command")
    packet = b64decode(command[len(PACKET):], validate=True)
    end = int.from_bytes(packet[2:4], "little") + 4
    if (packet[:2] != b"\x26\x00" or not end <= len(packet) <= end + 16
            or any(packet[end:])):
        raise ValueError("Invalid or repeated IR packet")
    durations = []
    pos = 4
    while pos < end:
        ticks = packet[pos]
        pos += 1
        if not ticks:
            if pos + 2 > end:
                raise ValueError("Truncated IR packet")
            ticks = int.from_bytes(packet[pos:pos + 2], "big")
            pos += 2
            if ticks < 256:
                raise ValueError("Invalid extended IR duration")
        durations.append(round(ticks * 1_000_000 / 32768))
    # Broadlink terminator is an idle period, never an extra mark.
    if len(durations) % 2 == 0 and packet[end-3:end] == b"\x00\x0d\x05":
        durations.pop()
    return _validate(durations, DEFAULT_HZ)


def packet(command):
    """Bridge to the existing AC decoders or a Broadlink destination only."""
    timings, frequency = decode(command)
    if frequency != DEFAULT_HZ:
        raise ValueError("Carrier cannot be preserved by this transport")
    # Keep every gap inside the frame. The encoder adds the final idle period.
    if timings[-1] < 0:
        timings = timings[:-1]
    return write_pulses(list(map(abs, timings)))

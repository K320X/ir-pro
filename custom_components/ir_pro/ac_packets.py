"""Strict IR pulse framing for the AC variants in ac_protocols.

Durations in the protocol descriptions are microseconds. Broadlink represents
them in ticks of 2**-15 s, with a special trailing idle period. No RF, replay
count, extra commands or partial frames are accepted here.
"""

from base64 import b64decode, b64encode
from dataclasses import dataclass


def read_pulses(code):
    if not isinstance(code, str) or not 100 <= len(code) <= 4096:
        return None
    try:
        packet = b64decode(code, validate=True)
    except ValueError:
        return None
    end = int.from_bytes(packet[2:4], "little") + 4
    if (packet[:2] != b"\x26\x00" or not end <= len(packet) <= end + 16
            or any(packet[end:]) or packet[end-3:end] != b"\x00\x0d\x05"):
        return None
    pulses = []
    i = 4
    while i < end - 3:
        ticks = packet[i]
        i += 1
        if not ticks:
            if i + 2 > end - 3:
                return None
            ticks = int.from_bytes(packet[i:i+2], "big")
            if ticks < 256:
                return None
            i += 2
        pulses.append(round(ticks * 1_000_000 / 32768))
    return pulses if len(pulses) % 2 else None


def write_pulses(pulses):
    data = bytearray()
    for us in pulses:
        ticks = round(us * 32768 / 1_000_000)
        if ticks < 256:
            data.append(ticks)
        else:
            data.append(0)
            data.extend(ticks.to_bytes(2, "big"))
    data.extend(b"\x00\x0d\x05")
    return b64encode(b"\x26\x00" + len(data).to_bytes(2, "little") + data).decode("ascii")


def _close(value, expected):
    return abs(value - expected) <= expected * 0.26


@dataclass(frozen=True)
class Wire:
    """One exact layout, including mandatory inter-section gaps and repeats."""

    header: tuple
    mark: int
    zero: int
    one: int
    sizes: tuple
    gap: int = 0
    preamble: tuple = ()
    msb: bool = False
    mirror: str = ""
    gree: bool = False

    @property
    def length(self):
        return self.sizes[0] if self.mirror else sum(self.sizes)

    def decode(self, pulses):
        expected = (len(self.preamble) + (len(self.header) + 2) * len(self.sizes)
                    + 16 * sum(self.sizes) + (4 if self.gree else 0) - 1)
        if not pulses or len(pulses) != expected:
            return None
        index = 0

        def match(values):
            nonlocal index
            for value in values:
                if not _close(pulses[index], value):
                    return False
                index += 1
            return True

        if not match(self.preamble):
            return None
        data = bytearray()
        for part, size in enumerate(self.sizes):
            if part and not match((self.gap,)):
                return None
            if (not self.gree or not part) and not match(self.header):
                return None
            for _ in range(size):
                value = 0
                for bit in range(8):
                    if not match((self.mark,)):
                        return None
                    space = pulses[index]
                    index += 1
                    if _close(space, self.one):
                        value |= 1 << (7 - bit if self.msb else bit)
                    elif not _close(space, self.zero):
                        return None
                data.append(value)
            if self.gree and part == 0 and not match(
                    (self.mark, self.zero, self.mark, self.one, self.mark, self.zero)):
                return None
            if not match((self.mark,)):
                return None
        if self.mirror:
            copy = data[self.length:]
            data = data[:self.length]
            if self._repeat(data) != copy:
                return None
        return bytes(data)

    def _repeat(self, data):
        return bytes(b ^ 255 for b in data) if self.mirror == "inverse" else data

    def encode(self, data):
        if len(data) != self.length:
            raise ValueError("Wrong AC packet length")
        if self.mirror:
            data = data + self._repeat(data)
        pulses = list(self.preamble)
        start = 0
        for part, size in enumerate(self.sizes):
            if part:
                pulses.append(self.gap)
            if not self.gree or not part:
                pulses.extend(self.header)
            for value in data[start:start+size]:
                for bit in range(8):
                    high = value & (1 << (7 - bit if self.msb else bit))
                    pulses.extend((self.mark, self.one if high else self.zero))
            start += size
            if self.gree and part == 0:
                pulses.extend((self.mark, self.zero, self.mark, self.one, self.mark, self.zero))
            pulses.append(self.mark)
        return write_pulses(pulses)

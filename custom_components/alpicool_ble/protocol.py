"""Alpicool BLE protocol: pure frame encoding/decoding. No I/O.

Frame: FE FE | len | cmd | payload | checksum (2B big-endian).
len = bytes following the len field (cmd + payload + 2-byte checksum).
checksum = sum of all preceding bytes; some firmwares send sum*2.
"""
from __future__ import annotations

HEADER = b"\xfe\xfe"


class ProtocolError(Exception):
    """Malformed or corrupt frame."""


def build_frame(cmd: int, payload: bytes = b"") -> bytes:
    body = HEADER + bytes([len(payload) + 3, cmd]) + payload
    return body + (sum(body) & 0xFFFF).to_bytes(2, "big")


def parse_frame(data: bytes) -> tuple[int, bytes]:
    if len(data) < 6 or data[:2] != HEADER:
        raise ProtocolError(f"bad header: {data.hex()}")
    length = data[2]
    if len(data) != length + 3:
        raise ProtocolError(f"length mismatch: {data.hex()}")
    expected = sum(data[:-2])
    got = int.from_bytes(data[-2:], "big")
    if got not in (expected & 0xFFFF, (expected * 2) & 0xFFFF):
        raise ProtocolError(f"bad checksum: {data.hex()}")
    return data[3], data[4:-2]


class FrameAccumulator:
    """Reassembles BLE notification chunks into complete frames."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, chunk: bytes) -> list[bytes]:
        self._buf.extend(chunk)
        frames: list[bytes] = []
        while True:
            start = self._buf.find(HEADER)
            if start < 0:
                # No full header found. Retain trailing 0xFE in case it's the first
                # byte of the next frame's header split across feed() calls.
                if self._buf and self._buf[-1] == HEADER[0]:
                    self._buf = self._buf[-1:]
                else:
                    self._buf.clear()
                break
            del self._buf[:start]
            if len(self._buf) < 3:
                break
            total = self._buf[2] + 3
            if len(self._buf) < total:
                break
            frames.append(bytes(self._buf[:total]))
            del self._buf[:total]
        return frames

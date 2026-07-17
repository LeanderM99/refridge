"""Alpicool BLE protocol: pure frame encoding/decoding. No I/O.

Frame: FE FE | len | cmd | payload | checksum (2B big-endian).
len = bytes following the len field (cmd + payload + 2-byte checksum).
checksum = sum of all preceding bytes; some firmwares send sum*2.

Validated live against a Hyckes HyFridge 65 Dual zone (2026-07-17, see
scripts/fridge_cli.py and .superpowers/sdd/task-4-report.md):

- query_command / bind_command / set_temp_command (CMD 0x05 zone1, 0x06
  zone2) all work exactly as encoded, with no bind required first: a
  brand-new, never-bound BleakClient connection can query and set zone
  temperatures immediately. bind_command() (CMD 0x00) is harmless and
  optional on this firmware.
- Quirk observed: writing CMD 0x05 (zone1 target) also overwrote the
  zone2 target byte in the *next* status frame to mirror the new zone1
  value, even though only zone1 was targeted. Writing CMD 0x06 (zone2
  target) did NOT similarly affect zone1. Always re-verify both zones'
  targets after any zone1 write and re-issue a zone2 write if it drifted.
- set_config_command (CMD 0x02) was NOT observed to have any effect on
  this real unit: eco_mode, locked, and battery_saver toggles were all
  silently ignored across every payload variant tried (26-byte and
  25-byte and 22-byte "telemetry-stripped" and 4-byte-minimal payloads;
  doubled checksum; sending bind_command first). Write-with-response
  failed outright with a GATT "Write Not Permitted" error, confirming
  the characteristic only accepts write-without-response (as already
  used elsewhere). The encoding below (26/14-byte echo-with-overrides)
  matches the protocol documented by neftaly/esphome-alpicool, so it is
  kept as the best-known implementation, but it is UNCONFIRMED against
  real hardware for this unit/firmware and should be treated with
  suspicion until a variant is found that actually takes effect.
"""
from __future__ import annotations

from dataclasses import dataclass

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


def _i8(b: int) -> int:
    return b - 256 if b > 127 else b


@dataclass(frozen=True)
class ZoneStatus:
    target: int
    current: int
    temp_max: int
    temp_min: int
    hysteresis: int
    corrections: tuple[int, int, int, int]


@dataclass(frozen=True)
class FridgeStatus:
    locked: bool
    powered: bool
    eco_mode: bool
    battery_saver: int
    start_delay: int
    fahrenheit: bool
    battery_percent: int
    voltage: float
    zones: tuple[ZoneStatus, ...]
    raw: bytes

    @property
    def dual_zone(self) -> bool:
        return len(self.zones) > 1


def parse_status(p: bytes) -> FridgeStatus:
    if len(p) < 18:
        raise ProtocolError(f"status payload too short: {p.hex()}")
    zone1 = ZoneStatus(
        target=_i8(p[4]), current=_i8(p[14]),
        temp_max=_i8(p[5]), temp_min=_i8(p[6]),
        hysteresis=_i8(p[7]),
        corrections=(_i8(p[10]), _i8(p[11]), _i8(p[12]), _i8(p[13])),
    )
    zones = (zone1,)
    if len(p) >= 28:
        zones += (ZoneStatus(
            target=_i8(p[18]), current=_i8(p[26]),
            temp_max=_i8(p[19]), temp_min=_i8(p[20]),
            hysteresis=_i8(p[21]),
            corrections=(_i8(p[22]), _i8(p[23]), _i8(p[24]), _i8(p[25])),
        ),)
    return FridgeStatus(
        locked=bool(p[0]), powered=bool(p[1]), eco_mode=bool(p[2]),
        battery_saver=p[3], start_delay=p[8], fahrenheit=bool(p[9]),
        battery_percent=p[15], voltage=p[16] + p[17] / 10,
        zones=zones, raw=bytes(p),
    )


CMD_BIND = 0x00
CMD_QUERY = 0x01
CMD_SET = 0x02
CMD_RESET = 0x04
CMD_SET_Z1 = 0x05
CMD_SET_Z2 = 0x06


def query_command() -> bytes:
    return build_frame(CMD_QUERY)


def bind_command() -> bytes:
    return build_frame(CMD_BIND)


def set_temp_command(zone: int, temp: int) -> bytes:
    if zone not in (0, 1):
        raise ValueError(f"zone must be 0 or 1, got {zone}")
    return build_frame(CMD_SET_Z1 if zone == 0 else CMD_SET_Z2,
                       (temp & 0xFF).to_bytes(1, "big"))


def set_config_command(
    status: FridgeStatus,
    *,
    locked: bool | None = None,
    powered: bool | None = None,
    eco_mode: bool | None = None,
    battery_saver: int | None = None,
) -> bytes:
    """Re-encode last known config with overrides (cmd 0x02).

    Single zone sends config bytes 0..13; dual zone 0..25. Telemetry
    bytes (current temp, battery, voltage) are echoed as received —
    the fridge ignores them, matching observed app behavior.
    """
    cfg = bytearray(status.raw[: 26 if status.dual_zone else 14])
    if locked is not None:
        cfg[0] = int(locked)
    if powered is not None:
        cfg[1] = int(powered)
    if eco_mode is not None:
        cfg[2] = int(eco_mode)
    if battery_saver is not None:
        cfg[3] = battery_saver
    return build_frame(CMD_SET, bytes(cfg))

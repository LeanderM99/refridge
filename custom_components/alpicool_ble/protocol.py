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
  this real unit across probe rounds 1-2: every payload tried was a
  variant of "echo the raw status bytes back with overrides" (26/25/22/
  14/4-byte lengths, doubled checksum, char 1235 vs 1237, response T/F,
  fragmented, bind-first). All were silently ignored. Root cause found
  2026-07-17 by decompiling the real Hyckes Android app (React
  Native + Hermes bytecode, extracted via `hbc-decompiler`): the app's
  `encodeSetOthers()` does NOT echo the raw status payload. For a
  dual-zone unit it builds a genuinely different 25-byte layout that
  replaces the interleaved telemetry bytes (leftCurrent/batPercent/
  voltage at status offsets 14-17, rightCurrent/runningStatus at 26-27)
  with zone2's max/min limits plus two extra fields never previously
  wired up: `hotTarget` (status offset 29) and `model` (status offset
  28, a device-type discriminator; observed as 3 on this HyFridge 65
  Dual zone), followed by a single trailing 0x00 pad byte. This
  encoding is DECOMPILED-VERIFIED (matches the real app's bytecode
  exactly) AND live-confirmed on the real HyFridge 65 Dual zone
  (2026-07-23): power off/on, eco off/on, lock on/off, and battery-saver
  low/mid each took effect and read back correctly, every change
  restored to baseline. The exact 25-byte frames sent are in
  .superpowers/sdd/task-4-report.md. See `set_config_command` docstring
  for the byte layout.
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
    model: int | None
    hot_target: int | None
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
    model = hot_target = None
    if len(p) >= 28:
        zones += (ZoneStatus(
            target=_i8(p[18]), current=_i8(p[26]),
            temp_max=_i8(p[19]), temp_min=_i8(p[20]),
            hysteresis=_i8(p[21]),
            corrections=(_i8(p[22]), _i8(p[23]), _i8(p[24]), _i8(p[25])),
        ),)
        # p[27] = runningStatus, not modeled (unused by any known client).
        if len(p) >= 29:
            model = _i8(p[28])
        if len(p) >= 30:
            hot_target = _i8(p[29])
    return FridgeStatus(
        locked=bool(p[0]), powered=bool(p[1]), eco_mode=bool(p[2]),
        battery_saver=p[3], start_delay=p[8], fahrenheit=bool(p[9]),
        battery_percent=p[15], voltage=p[16] + p[17] / 10,
        zones=zones, model=model, hot_target=hot_target, raw=bytes(p),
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

    Byte layout reverse-engineered 2026-07-17 from the real Hyckes
    Android app (`encodeSetOthers()` in its React Native/Hermes bundle,
    decompiled with hbc-decompiler) — NOT an echo of the raw status
    payload, which is what every earlier (failed) attempt assumed:

    - Single zone (status.model == 1): 14 bytes, byte-for-byte the
      same as status bytes 0..13 (locked, powered, run_mode,
      battery_saver, zone1 target/max/min/hysteresis, start_delay,
      unit, zone1 corrections x4).
    - Dual zone, status.model in 0..8 (all known real units, e.g. this
      HyFridge 65 Dual zone reports model == 3): the same 14 bytes,
      followed by zone2's target/max/min/hysteresis/corrections x4
      (status bytes 18..25 — note this is zone2's *limits*, not the
      telemetry bytes 14..17/26..27 that a naive raw-echo would send),
      then `hot_target` (status byte 29), `model` (status byte 28),
      and a single 0x00 pad byte. Total 25 bytes.
    - Dual zone, status.model >= 9: the app appends a further 9 bytes
      (runningStatus, a `sleep` field we don't parse, 7 zero pad
      bytes) that aren't reverse-engineered here — raises
      NotImplementedError rather than guess.

    This encoding is decompiled-verified against the app's bytecode
    AND live-validated against the real HyFridge 65 Dual zone on
    2026-07-23 (power/eco/lock/battery-saver each applied and read back
    correctly; see protocol.py module docstring).
    """
    base = bytearray(status.raw[:14])
    if locked is not None:
        base[0] = int(locked)
    if powered is not None:
        base[1] = int(powered)
    if eco_mode is not None:
        base[2] = int(eco_mode)
    if battery_saver is not None:
        base[3] = battery_saver

    if not status.dual_zone:
        return build_frame(CMD_SET, bytes(base))

    model = status.model if status.model is not None else 0
    if model == 1:
        payload = bytes(base)
    elif model < 9:
        zone2_limits = status.raw[18:26]  # target,max,min,hyst,corr x4
        hot_target = status.raw[29] if len(status.raw) > 29 else 0
        model_byte = status.raw[28] if len(status.raw) > 28 else model & 0xFF
        payload = bytes(base) + bytes(zone2_limits) + bytes([hot_target, model_byte, 0x00])
    else:
        raise NotImplementedError(
            f"set_config_command: status.model={model} (>=9) needs an extra "
            "runningStatus/sleep tail not yet reverse-engineered from the app "
            "(see encodeSetOthers's model>=9 branch); unsupported for now."
        )
    return build_frame(CMD_SET, payload)

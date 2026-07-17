# alpicool_ble HA Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Native Home Assistant custom integration controlling an Alpicool-protocol BLE fridge (Hyckes HyFridge 65 Dual zone) from a Raspberry Pi 4's onboard Bluetooth.

**Architecture:** Three layers — pure `protocol.py` (frame encode/decode, no I/O), `fridge.py` (async BLE client with persistent connection via bleak), and HA coordinator + entity platforms. A standalone CLI harness validates the protocol against the real fridge from the dev laptop before any HA code runs.

**Tech Stack:** Python 3.12, bleak ≥ 3.0, bleak-retry-connector (HA-provided), Home Assistant 2026.x custom integration APIs, pytest + pytest-asyncio.

## Global Constraints

- Domain: `alpicool_ble`. Repo root: `C:\Users\LeanderMihm\RiderProjects\refridge`.
- Reference fridge: MAC `74:47:75:AF:3D:5F`, BLE name `A1-5F3DAF754774`, dual-zone, in BLE range of the dev laptop. The Hyckes phone app MUST be closed during live tests (BLE is point-to-point).
- GATT: service `00001234-0000-1000-8000-00805f9b34fb`, write char `...1235` (write-without-response), notify char `...1236`. Do NOT subscribe to `...1237` in production code (undocumented; causes disconnects on some firmwares).
- Frame format: `FE FE | len | cmd | payload | checksum_hi | checksum_lo`. `len` = count of bytes after the len byte itself... **verified definition:** len = number of bytes following the len field (cmd + payload + 2-byte checksum). Checksum = big-endian 16-bit sum of ALL preceding bytes (header included). Accept both `sum` and `sum*2` when validating (firmware quirk).
- Commands: `0x00` bind, `0x01` query, `0x02` set-config, `0x04` reset (never used by us), `0x05` set zone-1 target (1 int8 param), `0x06` set zone-2 target (1 int8 param).
- Status payload layout (offsets relative to first byte after cmd): 0 locked, 1 powered, 2 run_mode (0=Max, 1=Eco), 3 battery_saver (0=Low,1=Mid,2=High), 4 z1_target (int8), 5 z1_max (int8), 6 z1_min (int8), 7 z1_hysteresis (int8), 8 start_delay, 9 temp_unit (0=°C,1=°F), 10–13 z1 corrections (int8 ×4), 14 z1_current (int8), 15 battery_percent, 16 volt_int, 17 volt_frac (V = int + frac/10). Dual zone (payload ≥ 28): 18 z2_target, 19 z2_max, 20 z2_min, 21 z2_hysteresis, 22–25 z2 corrections, 26 z2_current, 27 running_status, 28+ unknown.
- Real captured dual-zone frame (test fixture, 36 bytes): `fefe2101000101000608000200000000fe0002641a05ecf4ec0000000000ed000300076f`
- Single-zone reference frame (from neftaly docs, second fixture, 24 bytes): `fefe150100010000f114ec02000000000000f3640c03056c`
- Temperatures are °C throughout (int8). All user-visible strings via `strings.json`/translations (en + de).
- Windows dev laptop: use `py -3.12`/`python` and PowerShell-compatible commands. Tests must not require Home Assistant installed except where the plan says to attempt `pytest-homeassistant-custom-component` (with an explicit fallback if it won't install on Windows).
- Commit after every green test cycle. Conventional commit messages (`feat:`, `test:`, `docs:`, `chore:`).

---

### Task 1: Repo scaffolding + frame primitives (checksum, build, parse, reassembly)

**Files:**
- Create: `custom_components/alpicool_ble/__init__.py` (empty for now, filled in Task 6)
- Create: `custom_components/alpicool_ble/protocol.py`
- Create: `tests/test_protocol.py`
- Create: `requirements-dev.txt`, `pyproject.toml`, `.gitignore`

**Interfaces:**
- Produces: `build_frame(cmd: int, payload: bytes = b"") -> bytes`; `parse_frame(data: bytes) -> tuple[int, bytes]` (returns `(cmd, payload)`, raises `ProtocolError` on bad header/checksum); `class FrameAccumulator` with `feed(chunk: bytes) -> list[bytes]` (reassembles fragmented notifications into complete frames); `class ProtocolError(Exception)`.

- [ ] **Step 1: Scaffolding**

`requirements-dev.txt`:
```
bleak>=3.0
pytest>=8
pytest-asyncio>=0.23
```

`pyproject.toml`:
```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

`.gitignore`:
```
__pycache__/
*.pyc
.pytest_cache/
.venv/
```

Run: `pip install -r requirements-dev.txt`

- [ ] **Step 2: Write failing tests**

`tests/test_protocol.py`:
```python
import pytest
from custom_components.alpicool_ble.protocol import (
    ProtocolError, FrameAccumulator, build_frame, parse_frame,
)

QUERY = bytes.fromhex("fefe03010200")


def test_build_query_frame():
    assert build_frame(0x01) == QUERY


def test_build_set_temp_frame():
    # cmd 0x05, payload = int8 -20 (0xEC): fe+fe+04+05+ec = 0x2F1
    assert build_frame(0x05, bytes([0xEC])) == bytes.fromhex("fefe0405ec02f1")


def test_parse_frame_roundtrip():
    cmd, payload = parse_frame(build_frame(0x02, b"\x01\x02\x03"))
    assert cmd == 0x02
    assert payload == b"\x01\x02\x03"


def test_parse_frame_accepts_doubled_checksum():
    good = bytearray(build_frame(0x01))
    csum = int.from_bytes(good[-2:], "big") * 2
    good[-2:] = csum.to_bytes(2, "big")
    cmd, _ = parse_frame(bytes(good))
    assert cmd == 0x01


def test_parse_frame_rejects_bad_checksum():
    bad = bytearray(build_frame(0x01))
    bad[-1] ^= 0xFF
    with pytest.raises(ProtocolError):
        parse_frame(bytes(bad))


def test_parse_frame_rejects_bad_header():
    with pytest.raises(ProtocolError):
        parse_frame(bytes.fromhex("fefd03010200"))


def test_accumulator_reassembles_fragments():
    frame = build_frame(0x02, bytes(range(30)))  # long frame, > 20 bytes
    acc = FrameAccumulator()
    assert acc.feed(frame[:20]) == []
    assert acc.feed(frame[20:]) == [frame]


def test_accumulator_handles_two_frames_and_garbage():
    f1, f2 = build_frame(0x01), build_frame(0x05, b"\x05")
    acc = FrameAccumulator()
    out = acc.feed(b"\x00\x00" + f1 + f2)  # leading garbage skipped
    assert out == [f1, f2]
```

- [ ] **Step 3: Run tests, verify they fail**

Run: `python -m pytest tests/test_protocol.py -v`
Expected: FAIL — `ModuleNotFoundError` / `ImportError` for `protocol`.

- [ ] **Step 4: Implement `protocol.py` primitives**

```python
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
    return body + sum(body).to_bytes(2, "big")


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
```

- [ ] **Step 5: Run tests, verify pass**

Run: `python -m pytest tests/test_protocol.py -v`
Expected: 8 passed.

- [ ] **Step 6: Commit**

```powershell
git add -A; git commit -m "feat: protocol frame primitives (build, parse, reassembly)"
```

---

### Task 2: Status-frame parsing into FridgeStatus

**Files:**
- Modify: `custom_components/alpicool_ble/protocol.py`
- Modify: `tests/test_protocol.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class ZoneStatus: target: int; current: int; temp_max: int; temp_min: int; hysteresis: int; corrections: tuple[int, int, int, int]`
- Produces: `@dataclass(frozen=True) class FridgeStatus: locked: bool; powered: bool; eco_mode: bool; battery_saver: int; start_delay: int; fahrenheit: bool; battery_percent: int; voltage: float; zones: tuple[ZoneStatus, ...]; raw: bytes` and `parse_status(payload: bytes) -> FridgeStatus` (raises `ProtocolError` if payload < 18).

- [ ] **Step 1: Write failing tests**

Append to `tests/test_protocol.py`:
```python
from custom_components.alpicool_ble.protocol import FridgeStatus, parse_status

# Captured live from Hyckes HyFridge 65 Dual zone, 2026-07-17
DUAL_FRAME = bytes.fromhex(
    "fefe21010001010006080002000000"
    "00fe000264"
    "1a05ecf4ec0000000000ed000300"
    "076f"
)
# From neftaly/esphome-alpicool docs/protocol.md test vector
SINGLE_FRAME = bytes.fromhex("fefe150100010000f114ec02000000000000f3640c03056c")


def test_parse_status_dual_zone():
    cmd, payload = parse_frame(DUAL_FRAME)
    assert cmd == 0x01
    s = parse_status(payload)
    assert s.locked is False
    assert s.powered is True
    assert s.eco_mode is True
    assert s.battery_saver == 0
    assert s.fahrenheit is False
    assert s.battery_percent == 100
    assert s.voltage == pytest.approx(26.5)
    assert len(s.zones) == 2
    z1, z2 = s.zones
    assert (z1.target, z1.current, z1.temp_max, z1.temp_min) == (6, 2, 8, 0)
    assert z1.hysteresis == 2
    assert (z2.target, z2.current, z2.temp_max, z2.temp_min) == (-20, -19, -12, -20)


def test_parse_status_single_zone():
    cmd, payload = parse_frame(SINGLE_FRAME)
    s = parse_status(payload)
    assert len(s.zones) == 1
    z1 = s.zones[0]
    assert (z1.target, z1.current, z1.temp_max, z1.temp_min) == (-15, -13, 20, -20)
    assert s.powered is True
    assert s.eco_mode is False
    assert s.battery_percent == 100
    assert s.voltage == pytest.approx(12.3)


def test_parse_status_too_short():
    with pytest.raises(ProtocolError):
        parse_status(b"\x00" * 10)
```

- [ ] **Step 2: Run tests, verify the new ones fail**

Run: `python -m pytest tests/test_protocol.py -v -k status`
Expected: FAIL — `ImportError: cannot import name 'parse_status'`.

**Note:** if `test_parse_status_single_zone` fails on exact byte values once implemented, the SINGLE_FRAME hex above may have a transcription slip from the reference docs — re-derive it: payload must be `locked=0, powered=1, mode=0, saver=0, target=0xF1(-15), max=0x14(20), min=0xEC(-20), hyst=0x02, delay=0, unit=0, corr=00 00 00 00, current=0xF3(-13), pct=0x64, vint=0x0C, vfrac=0x03`, then rebuild the frame with `build_frame(0x01, payload)` and use that as the fixture. The dual-zone fixture is a live capture — it is ground truth; never "fix" it.

- [ ] **Step 3: Implement parsing**

Append to `protocol.py`:
```python
from dataclasses import dataclass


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
```

- [ ] **Step 4: Run all tests, verify pass**

Run: `python -m pytest tests/ -v`
Expected: 11 passed. (Apply the fixture re-derivation note from Step 2 if the single-zone vector needs correcting — but only that fixture, never the live capture.)

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "feat: status frame parsing (single + dual zone)"
```

---

### Task 3: Command builders (bind, query, set temp, set config)

**Files:**
- Modify: `custom_components/alpicool_ble/protocol.py`
- Modify: `tests/test_protocol.py`

**Interfaces:**
- Produces: `CMD_BIND = 0x00; CMD_QUERY = 0x01; CMD_SET = 0x02; CMD_SET_Z1 = 0x05; CMD_SET_Z2 = 0x06`
- Produces: `query_command() -> bytes`, `bind_command() -> bytes`, `set_temp_command(zone: int, temp: int) -> bytes` (zone 0/1), `set_config_command(status: FridgeStatus, *, locked=None, powered=None, eco_mode=None, battery_saver=None) -> bytes` — re-encodes the last known status with the given overrides.

- [ ] **Step 1: Write failing tests**

Append to `tests/test_protocol.py`:
```python
from custom_components.alpicool_ble.protocol import (
    bind_command, query_command, set_config_command, set_temp_command,
)


def test_query_and_bind_commands():
    assert query_command() == bytes.fromhex("fefe03010200")
    assert bind_command() == bytes.fromhex("fefe030001ff")


def test_set_temp_commands():
    assert set_temp_command(0, -20) == build_frame(0x05, b"\xec")
    assert set_temp_command(1, 4) == build_frame(0x06, b"\x04")
    with pytest.raises(ValueError):
        set_temp_command(2, 0)


def test_set_config_roundtrip_dual():
    _, payload = parse_frame(DUAL_FRAME)
    status = parse_status(payload)
    frame = set_config_command(status, eco_mode=False)
    cmd, out = parse_frame(frame)
    assert cmd == 0x02
    # config block mirrors the status config bytes with run_mode flipped
    assert out[2] == 0  # Max mode
    assert out[0:2] == payload[0:2]          # locked, powered unchanged
    assert out[3:18] == payload[3:18]        # saver..voltage-block region unchanged
    assert out[18:26] == payload[18:26]      # zone2 config unchanged
    assert len(out) == 26                    # dual-zone set payload: bytes 0..25


def test_set_config_single_zone_length():
    _, payload = parse_frame(SINGLE_FRAME)
    status = parse_status(payload)
    cmd, out = parse_frame(set_config_command(status, locked=True))
    assert cmd == 0x02
    assert out[0] == 1
    assert len(out) == 14
```

- [ ] **Step 2: Run, verify new tests fail**

Run: `python -m pytest tests/test_protocol.py -v -k command`
Expected: FAIL — ImportError.

- [ ] **Step 3: Implement**

Append to `protocol.py`:
```python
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
```

- [ ] **Step 4: Run all tests, verify pass**

Run: `python -m pytest tests/ -v`
Expected: all pass (15 tests). Note `test_query_and_bind_commands` expects bind = `fefe030001ff`: fe+fe+03+00 = 0x1FF. If it differs, trust `build_frame` and fix the literal in the test.

- [ ] **Step 5: Commit**

```powershell
git add -A; git commit -m "feat: command builders (bind, query, set temp, set config)"
```

---

### Task 4: Live CLI harness + real-fridge validation

**Files:**
- Create: `scripts/fridge_cli.py`
- Modify (if live results demand): `custom_components/alpicool_ble/protocol.py`, `tests/test_protocol.py`

**Interfaces:**
- Consumes: everything from `protocol.py` (Tasks 1–3 signatures).
- Produces: validated protocol knowledge; any corrections land in `protocol.py` + new fixtures. CLI commands: `status`, `watch`, `bind`, `set-temp <zone> <°C>`, `eco <on|off>`, `lock <on|off>`, `saver <low|mid|high>`, `power <on|off>`.

- [ ] **Step 1: Write the CLI**

`scripts/fridge_cli.py`:
```python
"""Live test harness for the Alpicool BLE protocol. Runs on the dev laptop.

Usage: python scripts/fridge_cli.py [--mac 74:47:75:AF:3D:5F] COMMAND [args]
Commands: status | watch | bind | set-temp ZONE TEMP | eco on|off |
          lock on|off | power on|off | saver low|mid|high
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bleak import BleakClient

from custom_components.alpicool_ble import protocol as P

WRITE_CH = "00001235-0000-1000-8000-00805f9b34fb"
NOTIFY_CH = "00001236-0000-1000-8000-00805f9b34fb"
DEFAULT_MAC = "74:47:75:AF:3D:5F"


def fmt(s: P.FridgeStatus) -> str:
    lines = [
        f"powered={s.powered} eco={s.eco_mode} locked={s.locked} "
        f"saver={('low', 'mid', 'high')[s.battery_saver]} "
        f"battery={s.battery_percent}% voltage={s.voltage:.1f}V",
    ]
    for i, z in enumerate(s.zones):
        lines.append(
            f"  zone{i + 1}: current={z.current}°C target={z.target}°C "
            f"range=[{z.temp_min}..{z.temp_max}] hyst={z.hysteresis}"
        )
    lines.append(f"  raw: {s.raw.hex(' ')}")
    return "\n".join(lines)


async def run(mac: str, cmds: list[bytes], watch: bool) -> None:
    acc = P.FrameAccumulator()
    statuses: asyncio.Queue[P.FridgeStatus] = asyncio.Queue()

    def on_notify(_, data: bytearray) -> None:
        for frame in acc.feed(bytes(data)):
            try:
                cmd, payload = P.parse_frame(frame)
            except P.ProtocolError as err:
                print(f"! {err}")
                continue
            if cmd == P.CMD_QUERY:
                statuses.put_nowait(P.parse_status(payload))
            else:
                print(f"< cmd={cmd:#04x} payload={payload.hex(' ')}")

    async with BleakClient(mac, timeout=20.0) as client:
        await client.start_notify(NOTIFY_CH, on_notify)
        for c in cmds:
            print(f"> {c.hex(' ')}")
            await client.write_gatt_char(WRITE_CH, c, response=False)
            await asyncio.sleep(1.0)
        await client.write_gatt_char(WRITE_CH, P.query_command(), response=False)
        while True:
            print(fmt(await asyncio.wait_for(statuses.get(), timeout=10)))
            if not watch:
                break
            await asyncio.sleep(10)
            await client.write_gatt_char(WRITE_CH, P.query_command(), response=False)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mac", default=DEFAULT_MAC)
    ap.add_argument("cmd", nargs="+")
    args = ap.parse_args()
    cmd, *rest = args.cmd
    on = rest[0] == "on" if rest else False
    pre: list[bytes] = []
    watch = cmd == "watch"

    async def with_status(build) -> None:
        # fetch a fresh status first, then send the derived set-config frame
        got: list[P.FridgeStatus] = []
        acc = P.FrameAccumulator()

        def cb(_, data: bytearray) -> None:
            for f in acc.feed(bytes(data)):
                c, p = P.parse_frame(f)
                if c == P.CMD_QUERY:
                    got.append(P.parse_status(p))

        async with BleakClient(args.mac, timeout=20.0) as client:
            await client.start_notify(NOTIFY_CH, cb)
            await client.write_gatt_char(WRITE_CH, P.query_command(), response=False)
            for _ in range(50):
                if got:
                    break
                await asyncio.sleep(0.2)
            frame = build(got[0])
            print(f"> {frame.hex(' ')}")
            await client.write_gatt_char(WRITE_CH, frame, response=False)
            await asyncio.sleep(1.5)
            await client.write_gatt_char(WRITE_CH, P.query_command(), response=False)
            n = len(got)
            for _ in range(50):
                if len(got) > n:
                    break
                await asyncio.sleep(0.2)
            print(fmt(got[-1]))

    if cmd in ("status", "watch"):
        asyncio.run(run(args.mac, pre, watch))
    elif cmd == "bind":
        asyncio.run(run(args.mac, [P.bind_command()], False))
    elif cmd == "set-temp":
        zone, temp = int(rest[0]) - 1, int(rest[1])
        asyncio.run(run(args.mac, [P.set_temp_command(zone, temp)], False))
    elif cmd == "eco":
        asyncio.run(with_status(lambda s: P.set_config_command(s, eco_mode=on)))
    elif cmd == "lock":
        asyncio.run(with_status(lambda s: P.set_config_command(s, locked=on)))
    elif cmd == "power":
        asyncio.run(with_status(lambda s: P.set_config_command(s, powered=on)))
    elif cmd == "saver":
        level = {"low": 0, "mid": 1, "high": 2}[rest[0]]
        asyncio.run(with_status(lambda s: P.set_config_command(s, battery_saver=level)))
    else:
        ap.error(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Live validation — status**

Run: `python scripts/fridge_cli.py status`
Expected: printed status matching fridge display (zone1 ~2 °C, zone2 ~−19 °C region). If parsing errors appear, fix `protocol.py`, add the offending raw frame as a pytest fixture, re-run unit tests.

- [ ] **Step 3: Live validation — setpoint (reversible)**

Run: `python scripts/fridge_cli.py set-temp 1 5` then `python scripts/fridge_cli.py status`
Expected: zone1 target becomes 5. Restore: `python scripts/fridge_cli.py set-temp 1 6`. Check the fridge's own display agrees. Repeat for zone 2 (e.g. −19, restore −20).

- [ ] **Step 4: Live validation — config sets (reversible)**

Run in order, checking status + fridge display after each: `eco off` → `eco on`; `lock on` → `lock off`; `saver mid` → `saver low`. Do NOT test `power off` unless the user confirms (it stops cooling; ask first). If any set-config write is ignored or garbles state: fall back to trying payload length 14 vs 26 vs full-payload-echo variants; whichever the fridge accepts becomes the documented behavior — update `set_config_command` + unit tests accordingly.

- [ ] **Step 5: Live validation — bind necessity**

Fully disconnect, then from a *fresh* connection run `status` WITHOUT bind. If it answers (expected, matches earlier probe), bind is optional for this firmware → note in README. Also run `bind` once to observe behavior (fridge may show "APP"); document.

- [ ] **Step 6: Record findings + commit**

Update `protocol.py` docstring with any corrections; ensure `python -m pytest tests/ -v` passes.

```powershell
git add -A; git commit -m "feat: live CLI harness; protocol validated against HyFridge 65 dual-zone"
```

---

### Task 5: Async fridge client (`fridge.py`)

**Files:**
- Create: `custom_components/alpicool_ble/fridge.py`
- Create: `tests/test_fridge.py`

**Interfaces:**
- Consumes: `protocol.py` (all of it); `bleak.BleakClient`; `bleak_retry_connector.establish_connection` (available inside HA; for tests, injected).
- Produces:
  ```python
  class AlpicoolFridge:
      def __init__(self, get_ble_device, *, connector=None) -> None: ...
      # get_ble_device: callable returning a BLEDevice (or MAC str for tests)
      # connector: async callable (ble_device) -> BleakClient-like; defaults
      #            to bleak_retry_connector.establish_connection
      status: FridgeStatus | None      # last parsed status
      async def async_update(self) -> FridgeStatus  # connect if needed, query, wait ≤8s
      async def async_set_temp(self, zone: int, temp: int) -> None
      async def async_set_config(self, **overrides) -> None  # locked/powered/eco_mode/battery_saver
      async def async_bind(self) -> None
      async def disconnect(self) -> None
      @property
      def connected(self) -> bool
  ```
  All setters call `async_update()`-equivalent refresh afterward; raise `FridgeError(Exception)` on timeout/disconnection.

- [ ] **Step 1: Write failing tests with a fake client**

`tests/test_fridge.py`:
```python
import asyncio
import pytest
from custom_components.alpicool_ble import protocol as P
from custom_components.alpicool_ble.fridge import AlpicoolFridge, FridgeError

DUAL_FRAME = bytes.fromhex(
    "fefe21010001010006080002000000"
    "00fe000264"
    "1a05ecf4ec0000000000ed000300"
    "076f"
)


class FakeClient:
    """Emulates the fridge: replies to query writes via the notify callback."""

    def __init__(self):
        self.is_connected = True
        self.written: list[bytes] = []
        self._cb = None
        self.reply = DUAL_FRAME

    async def start_notify(self, char, cb):
        self._cb = cb

    async def write_gatt_char(self, char, data, response=False):
        self.written.append(bytes(data))
        cmd, _ = P.parse_frame(bytes(data))
        if cmd in (P.CMD_QUERY, P.CMD_SET) and self.reply:
            # fragment like real BLE (20-byte MTU) to exercise reassembly
            self._cb(None, bytearray(self.reply[:20]))
            self._cb(None, bytearray(self.reply[20:]))

    async def disconnect(self):
        self.is_connected = False


@pytest.fixture
def fake():
    return FakeClient()


@pytest.fixture
def fridge(fake):
    async def connector(_device):
        return fake
    return AlpicoolFridge(lambda: "74:47:75:AF:3D:5F", connector=connector)


async def test_update_returns_parsed_status(fridge):
    status = await fridge.async_update()
    assert status.dual_zone and status.zones[0].current == 2
    assert fridge.status is status


async def test_set_temp_writes_command_and_refreshes(fridge, fake):
    await fridge.async_update()
    await fridge.async_set_temp(0, 5)
    assert P.set_temp_command(0, 5) in fake.written
    assert fake.written[-1] == P.query_command()  # refresh after set


async def test_set_config_requires_status_and_writes(fridge, fake):
    await fridge.async_update()
    await fridge.async_set_config(eco_mode=False)
    cmd, payload = P.parse_frame(fake.written[-2])
    assert cmd == P.CMD_SET and payload[2] == 0


async def test_update_times_out_as_fridge_error(fridge, fake):
    fake.reply = None
    with pytest.raises(FridgeError):
        await asyncio.wait_for(fridge.async_update(), timeout=12)
```

- [ ] **Step 2: Run, verify fail**

Run: `python -m pytest tests/test_fridge.py -v`
Expected: FAIL — no module `fridge`.

- [ ] **Step 3: Implement `fridge.py`**

```python
"""Async BLE client for Alpicool-protocol fridges."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from . import protocol as P

_LOGGER = logging.getLogger(__name__)

WRITE_CH = "00001235-0000-1000-8000-00805f9b34fb"
NOTIFY_CH = "00001236-0000-1000-8000-00805f9b34fb"
STATUS_TIMEOUT = 8.0


class FridgeError(Exception):
    """Communication with the fridge failed."""


async def _default_connector(ble_device: Any):
    from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

    return await establish_connection(
        BleakClientWithServiceCache, ble_device, ble_device.address
    )


class AlpicoolFridge:
    def __init__(
        self,
        get_ble_device: Callable[[], Any],
        *,
        connector: Callable[[Any], Awaitable[Any]] | None = None,
    ) -> None:
        self._get_ble_device = get_ble_device
        self._connector = connector or _default_connector
        self._client: Any = None
        self._acc = P.FrameAccumulator()
        self._status_waiter: asyncio.Future[P.FridgeStatus] | None = None
        self._lock = asyncio.Lock()
        self.status: P.FridgeStatus | None = None

    @property
    def connected(self) -> bool:
        return bool(self._client and self._client.is_connected)

    def _on_notify(self, _char: Any, data: bytearray) -> None:
        for frame in self._acc.feed(bytes(data)):
            try:
                cmd, payload = P.parse_frame(frame)
            except P.ProtocolError as err:
                _LOGGER.debug("dropping bad frame: %s", err)
                continue
            if cmd == P.CMD_QUERY:
                try:
                    self.status = P.parse_status(payload)
                except P.ProtocolError as err:
                    _LOGGER.debug("bad status payload: %s", err)
                    continue
                if self._status_waiter and not self._status_waiter.done():
                    self._status_waiter.set_result(self.status)

    async def _ensure_connected(self) -> None:
        if self.connected:
            return
        self._acc = P.FrameAccumulator()
        try:
            self._client = await self._connector(self._get_ble_device())
            await self._client.start_notify(NOTIFY_CH, self._on_notify)
        except Exception as err:  # bleak raises many exception types
            self._client = None
            raise FridgeError(f"connect failed: {err}") from err

    async def _write(self, frame: bytes) -> None:
        try:
            await self._client.write_gatt_char(WRITE_CH, frame, response=False)
        except Exception as err:
            raise FridgeError(f"write failed: {err}") from err

    async def _query(self) -> P.FridgeStatus:
        loop = asyncio.get_running_loop()
        self._status_waiter = loop.create_future()
        await self._write(P.query_command())
        try:
            return await asyncio.wait_for(self._status_waiter, STATUS_TIMEOUT)
        except asyncio.TimeoutError as err:
            raise FridgeError("no status reply from fridge") from err
        finally:
            self._status_waiter = None

    async def async_update(self) -> P.FridgeStatus:
        async with self._lock:
            await self._ensure_connected()
            return await self._query()

    async def async_set_temp(self, zone: int, temp: int) -> None:
        async with self._lock:
            await self._ensure_connected()
            await self._write(P.set_temp_command(zone, temp))
            await asyncio.sleep(0.5)
            await self._query()

    async def async_set_config(self, **overrides: Any) -> None:
        async with self._lock:
            await self._ensure_connected()
            if self.status is None:
                await self._query()
            await self._write(P.set_config_command(self.status, **overrides))
            await asyncio.sleep(0.5)
            await self._query()

    async def async_bind(self) -> None:
        async with self._lock:
            await self._ensure_connected()
            await self._write(P.bind_command())

    async def disconnect(self) -> None:
        if self._client:
            try:
                await self._client.disconnect()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass
            self._client = None
```

- [ ] **Step 4: Run all tests, verify pass**

Run: `python -m pytest tests/ -v`
Expected: all pass.

- [ ] **Step 5: Live smoke via CLI-equivalent (optional but cheap)**

Run: `python -c "import asyncio, sys; sys.path.insert(0,'.'); from custom_components.alpicool_ble.fridge import AlpicoolFridge; from bleak import BleakClient; asyncio.run((lambda f=AlpicoolFridge(lambda: '74:47:75:AF:3D:5F', connector=lambda d: BleakClient(d, timeout=20).__aenter__()): (f.async_update()))())" `
If this one-liner is unwieldy on PowerShell, add `scripts/smoke_fridge.py` with the same content spelled out. Expected: no exception.

- [ ] **Step 6: Commit**

```powershell
git add -A; git commit -m "feat: async fridge BLE client with reconnect-safe request/response"
```

---

### Task 6: HA integration core (manifest, const, setup, coordinator)

**Files:**
- Create: `custom_components/alpicool_ble/manifest.json`
- Create: `custom_components/alpicool_ble/const.py`
- Create: `custom_components/alpicool_ble/coordinator.py`
- Modify: `custom_components/alpicool_ble/__init__.py`

**Interfaces:**
- Consumes: `AlpicoolFridge` (Task 5).
- Produces: `DOMAIN = "alpicool_ble"`; `AlpicoolCoordinator(DataUpdateCoordinator[FridgeStatus])` with attr `fridge: AlpicoolFridge`; `async_setup_entry` storing the coordinator in `entry.runtime_data`; `PLATFORMS = [Platform.CLIMATE, Platform.SENSOR, Platform.SELECT, Platform.SWITCH]`.

- [ ] **Step 1: manifest.json**

```json
{
  "domain": "alpicool_ble",
  "name": "Alpicool BLE Fridge",
  "codeowners": ["@leandermihm"],
  "config_flow": true,
  "bluetooth": [
    { "service_uuid": "00001234-0000-1000-8000-00805f9b34fb", "connectable": true },
    { "local_name": "A1-*", "connectable": true }
  ],
  "dependencies": ["bluetooth_adapters"],
  "documentation": "https://github.com/leandermihm/refridge",
  "integration_type": "device",
  "iot_class": "local_polling",
  "requirements": [],
  "version": "0.1.0"
}
```

- [ ] **Step 2: const.py**

```python
from homeassistant.const import Platform

DOMAIN = "alpicool_ble"
PLATFORMS = [Platform.CLIMATE, Platform.SENSOR, Platform.SELECT, Platform.SWITCH]
UPDATE_INTERVAL_SECONDS = 30
BATTERY_SAVER_OPTIONS = ["low", "medium", "high"]
```

- [ ] **Step 3: coordinator.py**

```python
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, UPDATE_INTERVAL_SECONDS
from .fridge import AlpicoolFridge, FridgeError
from .protocol import FridgeStatus

_LOGGER = logging.getLogger(__name__)

type AlpicoolConfigEntry = ConfigEntry[AlpicoolCoordinator]


class AlpicoolCoordinator(DataUpdateCoordinator[FridgeStatus]):
    def __init__(self, hass: HomeAssistant, entry: AlpicoolConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}-{entry.unique_id}",
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
            config_entry=entry,
        )
        self.address: str = entry.data["address"]

        def get_ble_device():
            device = bluetooth.async_ble_device_from_address(
                hass, self.address, connectable=True
            )
            if device is None:
                raise FridgeError(f"fridge {self.address} not present")
            return device

        self.fridge = AlpicoolFridge(get_ble_device)

    async def _async_setup(self) -> None:
        try:
            await self.fridge.async_update()
        except FridgeError as err:
            raise ConfigEntryNotReady(str(err)) from err

    async def _async_update_data(self) -> FridgeStatus:
        try:
            return await self.fridge.async_update()
        except FridgeError as err:
            raise UpdateFailed(str(err)) from err
```

- [ ] **Step 4: `__init__.py`**

```python
from __future__ import annotations

from homeassistant.core import HomeAssistant

from .const import PLATFORMS
from .coordinator import AlpicoolConfigEntry, AlpicoolCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: AlpicoolConfigEntry) -> bool:
    coordinator = AlpicoolCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AlpicoolConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await entry.runtime_data.fridge.disconnect()
    return unload_ok
```

- [ ] **Step 5: Syntax check (HA not installable on this laptop is expected)**

Run: `python -m py_compile custom_components/alpicool_ble/__init__.py custom_components/alpicool_ble/coordinator.py custom_components/alpicool_ble/const.py`
Expected: no output. Then attempt the full HA test harness ONCE: `pip install pytest-homeassistant-custom-component`. If it installs cleanly, add a minimal loading test later; if it fails on Windows (likely), skip — HA-layer validation happens on the Pi in Task 9. Note the outcome in README's development section.

- [ ] **Step 6: Commit**

```powershell
git add -A; git commit -m "feat: HA integration core (manifest, coordinator, setup)"
```

---

### Task 7: Config flow + strings + translations

**Files:**
- Create: `custom_components/alpicool_ble/config_flow.py`
- Create: `custom_components/alpicool_ble/strings.json`
- Create: `custom_components/alpicool_ble/translations/en.json`
- Create: `custom_components/alpicool_ble/translations/de.json`

**Interfaces:**
- Consumes: `DOMAIN` (Task 6). Config entry data: `{"address": "<MAC>"}`; unique_id = MAC.
- Produces: discovery flow (`async_step_bluetooth` → `async_step_bluetooth_confirm`) and manual flow (`async_step_user` listing discovered `A1-*` devices).

- [ ] **Step 1: config_flow.py**

```python
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN

FRIDGE_SERVICE_UUID = "00001234-0000-1000-8000-00805f9b34fb"


class AlpicoolConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": discovery_info.name}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._discovery is not None
        if user_input is not None:
            return self.async_create_entry(
                title=self._discovery.name or self._discovery.address,
                data={"address": self._discovery.address},
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": self._discovery.name},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        candidates = {
            info.address: f"{info.name} ({info.address})"
            for info in async_discovered_service_info(self.hass, connectable=True)
            if FRIDGE_SERVICE_UUID in info.service_uuids
            or (info.name or "").startswith("A1-")
        }
        if user_input is not None:
            address = user_input["address"]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=candidates.get(address, address), data={"address": address}
            )
        if not candidates:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required("address"): vol.In(candidates)}),
        )
```

- [ ] **Step 2: strings.json**

```json
{
  "config": {
    "flow_title": "{name}",
    "step": {
      "bluetooth_confirm": {
        "title": "Set up Alpicool BLE fridge",
        "description": "Set up {name}? The manufacturer's phone app must be closed — the fridge accepts only one Bluetooth connection at a time."
      },
      "user": {
        "title": "Select fridge",
        "data": { "address": "Device" }
      }
    },
    "abort": {
      "already_configured": "Device is already configured",
      "no_devices_found": "No Alpicool-protocol fridges found nearby"
    }
  }
}
```

- [ ] **Step 3: translations**

`translations/en.json`: identical content to `strings.json`.
`translations/de.json`:
```json
{
  "config": {
    "flow_title": "{name}",
    "step": {
      "bluetooth_confirm": {
        "title": "Alpicool-BLE-Kühlbox einrichten",
        "description": "{name} einrichten? Die Hersteller-App muss geschlossen sein — die Kühlbox erlaubt nur eine Bluetooth-Verbindung gleichzeitig."
      },
      "user": {
        "title": "Kühlbox auswählen",
        "data": { "address": "Gerät" }
      }
    },
    "abort": {
      "already_configured": "Gerät ist bereits eingerichtet",
      "no_devices_found": "Keine Alpicool-Kühlboxen in der Nähe gefunden"
    }
  }
}
```

- [ ] **Step 4: Syntax check + commit**

Run: `python -m py_compile custom_components/alpicool_ble/config_flow.py` and `python -c "import json,glob; [json.load(open(f, encoding='utf-8')) for f in glob.glob('custom_components/alpicool_ble/*.json') + glob.glob('custom_components/alpicool_ble/translations/*.json')]"`
Expected: no output.

```powershell
git add -A; git commit -m "feat: bluetooth discovery config flow with en/de translations"
```

---

### Task 8: Entity platforms (climate ×2, sensor, select, switch)

**Files:**
- Create: `custom_components/alpicool_ble/entity.py`
- Create: `custom_components/alpicool_ble/climate.py`
- Create: `custom_components/alpicool_ble/sensor.py`
- Create: `custom_components/alpicool_ble/select.py`
- Create: `custom_components/alpicool_ble/switch.py`

**Interfaces:**
- Consumes: `AlpicoolCoordinator` (`.data: FridgeStatus`, `.fridge`, `.address`), `FridgeStatus`/`ZoneStatus` fields as defined in Task 2, `BATTERY_SAVER_OPTIONS` from const.
- Produces: entities; base class `AlpicoolEntity(CoordinatorEntity[AlpicoolCoordinator])` providing shared `DeviceInfo`.

- [ ] **Step 1: entity.py**

```python
from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AlpicoolCoordinator


class AlpicoolEntity(CoordinatorEntity[AlpicoolCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: AlpicoolCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            identifiers={(DOMAIN, coordinator.address)},
            manufacturer="Alpicool OEM",
            name="Fridge",
        )
```

- [ ] **Step 2: climate.py**

```python
from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AlpicoolConfigEntry
from .entity import AlpicoolEntity
from .fridge import FridgeError

PRESET_MAX = "max"
PRESET_ECO = "eco"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlpicoolConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    zones = len(coordinator.data.zones)
    async_add_entities(AlpicoolZoneClimate(coordinator, i, zones) for i in range(zones))


class AlpicoolZoneClimate(AlpicoolEntity, ClimateEntity):
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL]
    _attr_preset_modes = [PRESET_MAX, PRESET_ECO]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_target_temperature_step = 1.0

    def __init__(self, coordinator, zone: int, zone_count: int) -> None:
        super().__init__(coordinator, f"zone{zone + 1}")
        self._zone = zone
        self._attr_translation_key = "zone" if zone_count > 1 else "fridge"
        self._attr_translation_placeholders = {"zone": str(zone + 1)}

    @property
    def _z(self):
        return self.coordinator.data.zones[self._zone]

    @property
    def current_temperature(self) -> float:
        return float(self._z.current)

    @property
    def target_temperature(self) -> float:
        return float(self._z.target)

    @property
    def min_temp(self) -> float:
        return float(self._z.temp_min)

    @property
    def max_temp(self) -> float:
        return float(self._z.temp_max)

    @property
    def hvac_mode(self) -> HVACMode:
        return HVACMode.COOL if self.coordinator.data.powered else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction:
        return HVACAction.COOLING if self.coordinator.data.powered else HVACAction.OFF

    @property
    def preset_mode(self) -> str:
        return PRESET_ECO if self.coordinator.data.eco_mode else PRESET_MAX

    async def _call(self, coro) -> None:
        try:
            await coro
        except FridgeError as err:
            raise HomeAssistantError(f"Fridge command failed: {err}") from err
        self.coordinator.async_set_updated_data(self.coordinator.fridge.status)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        await self._call(
            self.coordinator.fridge.async_set_temp(
                self._zone, round(kwargs[ATTR_TEMPERATURE])
            )
        )

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self._call(
            self.coordinator.fridge.async_set_config(
                powered=hvac_mode == HVACMode.COOL
            )
        )

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self._call(
            self.coordinator.fridge.async_set_config(
                eco_mode=preset_mode == PRESET_ECO
            )
        )
```

- [ ] **Step 3: sensor.py**

```python
from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfElectricPotential, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AlpicoolConfigEntry
from .entity import AlpicoolEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlpicoolConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        AlpicoolZoneTempSensor(coordinator, i)
        for i in range(len(coordinator.data.zones))
    ]
    entities.append(AlpicoolVoltageSensor(coordinator))
    async_add_entities(entities)


class AlpicoolZoneTempSensor(AlpicoolEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_translation_key = "zone_temperature"

    def __init__(self, coordinator, zone: int) -> None:
        super().__init__(coordinator, f"zone{zone + 1}_temperature")
        self._zone = zone
        self._attr_translation_placeholders = {"zone": str(zone + 1)}

    @property
    def native_value(self) -> int:
        return self.coordinator.data.zones[self._zone].current


class AlpicoolVoltageSensor(AlpicoolEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 1
    _attr_translation_key = "input_voltage"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "input_voltage")

    @property
    def native_value(self) -> float:
        return self.coordinator.data.voltage
```

- [ ] **Step 4: select.py and switch.py**

`select.py`:
```python
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import BATTERY_SAVER_OPTIONS
from .coordinator import AlpicoolConfigEntry
from .entity import AlpicoolEntity
from .fridge import FridgeError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlpicoolConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([AlpicoolBatterySaverSelect(entry.runtime_data)])


class AlpicoolBatterySaverSelect(AlpicoolEntity, SelectEntity):
    _attr_options = BATTERY_SAVER_OPTIONS
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "battery_saver"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "battery_saver")

    @property
    def current_option(self) -> str:
        return BATTERY_SAVER_OPTIONS[self.coordinator.data.battery_saver]

    async def async_select_option(self, option: str) -> None:
        try:
            await self.coordinator.fridge.async_set_config(
                battery_saver=BATTERY_SAVER_OPTIONS.index(option)
            )
        except FridgeError as err:
            raise HomeAssistantError(f"Fridge command failed: {err}") from err
        self.coordinator.async_set_updated_data(self.coordinator.fridge.status)
```

`switch.py`:
```python
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AlpicoolConfigEntry
from .entity import AlpicoolEntity
from .fridge import FridgeError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlpicoolConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([AlpicoolLockSwitch(entry.runtime_data)])


class AlpicoolLockSwitch(AlpicoolEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "panel_lock"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "panel_lock")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.locked

    async def _set(self, locked: bool) -> None:
        try:
            await self.coordinator.fridge.async_set_config(locked=locked)
        except FridgeError as err:
            raise HomeAssistantError(f"Fridge command failed: {err}") from err
        self.coordinator.async_set_updated_data(self.coordinator.fridge.status)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)
```

- [ ] **Step 5: Entity translations**

Add to `strings.json` AND `translations/en.json` a top-level `"entity"` key (merge into the existing JSON object):
```json
{
  "entity": {
    "climate": {
      "fridge": { "name": "Fridge" },
      "zone": { "name": "Zone {zone}" }
    },
    "sensor": {
      "zone_temperature": { "name": "Zone {zone} temperature" },
      "input_voltage": { "name": "Input voltage" }
    },
    "select": {
      "battery_saver": {
        "name": "Battery protection",
        "state": { "low": "Low", "medium": "Medium", "high": "High" }
      }
    },
    "switch": { "panel_lock": { "name": "Panel lock" } }
  }
}
```
`translations/de.json` equivalent: Zone {zone} → "Zone {zone}", temperature → "Temperatur Zone {zone}", "Eingangsspannung", "Batterieschutz" (Niedrig/Mittel/Hoch), "Tastensperre", climate fridge name "Kühlbox".

- [ ] **Step 6: Syntax check + commit**

Run: `python -m py_compile custom_components/alpicool_ble/entity.py custom_components/alpicool_ble/climate.py custom_components/alpicool_ble/sensor.py custom_components/alpicool_ble/select.py custom_components/alpicool_ble/switch.py` and re-run the JSON validity one-liner from Task 7.
Expected: no output. Also run full test suite: `python -m pytest tests/ -v` — all pass.

```powershell
git add -A; git commit -m "feat: climate, sensor, select, switch entity platforms"
```

---

### Task 9: HACS metadata, README, deploy to Pi, end-to-end validation

**Files:**
- Create: `hacs.json`, `README.md`

**Interfaces:**
- Consumes: everything. Produces the shippable repo + verified install.

- [ ] **Step 1: hacs.json**

```json
{
  "name": "Alpicool BLE Fridge",
  "render_readme": true,
  "homeassistant": "2025.6.0"
}
```

- [ ] **Step 2: README.md**

Write a README covering: what it is (HA integration for Alpicool-protocol BLE fridges — Alpicool, Hyckes HyFridge, Brass Monkey and other rebadges); verified hardware (Hyckes HyFridge 65 Dual zone); features/entities table (from spec); requirements (HA with a Bluetooth adapter in range); install (HACS custom repo or manual copy of `custom_components/alpicool_ble`); setup (auto-discovery, app must be closed, one BLE client at a time); known limitations (power/mode/lock are global across zones; Powerpack %, °F out of scope); protocol documentation (frame format, command table, full status byte-offset table from the Global Constraints section, both test vectors, checksum incl. ×2 quirk, bind findings from Task 4); development section (pytest, fridge_cli.py usage); credits to neftaly/esphome-alpicool, klightspeed/BrassMonkeyFridgeMonitor, johnelliott/alpicoold.

- [ ] **Step 3: Commit**

```powershell
git add -A; git commit -m "docs: README with protocol reference; HACS metadata"
```

- [ ] **Step 4: Deploy to the Pi**

Copy `custom_components/alpicool_ble` to the HA OS box at `/config/custom_components/alpicool_ble` (Samba share `\\homeassistant.local\config\` or the SSH add-on with `scp -r`). Ask the user which access method they have set up if neither responds. Then restart Home Assistant (Settings → System → Restart, or `ha core restart` via SSH).

- [ ] **Step 5: End-to-end validation checklist (with the user, fridge in the van)**

1. Phone app closed. HA Settings → Devices: "Alpicool BLE Fridge A1-5F3DAF754774" appears as discovered → Configure → success.
2. Device page shows: 2 climate entities (Zone 1 ~2 °C, Zone 2 ~−19 °C), 2 temperature sensors, input voltage ~26.5 V, battery protection select, panel lock switch.
3. Change Zone 1 target via HA → fridge display updates. Change it back.
4. Toggle Eco/Max preset → fridge display updates. Restore.
5. Walk the laptop test: while HA is connected, phone app cannot connect (expected).
6. Reconnect resilience: restart the fridge (or briefly power-cycle it) → entities go unavailable → recover within ~1–2 poll cycles.
7. Check HA logs (Settings → System → Logs) for `alpicool_ble` errors; investigate any.

- [ ] **Step 6: Final commit + tag**

```powershell
git add -A; git commit -m "chore: v0.1.0 validated on HyFridge 65 dual-zone via HA OS / Pi 4"; git tag v0.1.0
```

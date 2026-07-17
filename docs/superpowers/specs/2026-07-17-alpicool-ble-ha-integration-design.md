# alpicool_ble — Home Assistant integration for Alpicool-protocol BLE fridges

**Date:** 2026-07-17
**Status:** Approved design
**Reference device:** Hyckes HyFridge 65 (single zone), MAC `74:47:75:AF:3D:5F`, BLE name `A1-5F3DAF754774`
**Target platform:** Home Assistant OS on Raspberry Pi 4, onboard Bluetooth adapter

## Goal

A native Home Assistant custom integration (`custom_components/alpicool_ble`) that monitors and controls Alpicool-family BLE compressor fridges (Alpicool, Hyckes, Brass Monkey, and other OEM rebadges) over the Pi's own Bluetooth. No extra hardware (no ESP32), no MQTT broker. HACS-compatible repo layout.

## Verified protocol facts (captured 2026-07-17 from the real fridge via Windows laptop + bleak)

- GATT: vendor service `00001234-0000-1000-8000-00805f9b34fb`
  - `0x1235` — write-without-response (commands to fridge)
  - `0x1236` — read/notify (status frames from fridge)
  - `0x1237` — write/notify (mirrors 1236 in observed traffic)
- Query frame `FE FE 03 01 02 00` returns a status frame.
- Checksum: 2-byte big-endian sum of all preceding bytes (verified against capture).
- Captured status frame (36 bytes):
  `fe fe 21 01 00 01 01 00 06 08 00 02 00 00 00 00 fe 00 02 64 1a 05 ec f4 ec 00 00 00 00 00 ed 00 03 00 07 6f`
  Confirmed so far: byte4 locked=0, byte5 powered=1, byte6 run mode=Eco, plausible 100 (%) and 26.5 (V) at bytes 19–21. Frame is longer than the documented single-zone Alpicool frame; full byte map is established empirically during implementation (see Byte-mapping).
- No physical bind button-press was required for the laptop to query; whether new clients need the bind command (cmd `0x00`) is determined during testing.

## Architecture

Three layers, strictly separated:

1. **`protocol.py`** — pure functions, no I/O. Frame building (bind, query, set), status-frame parsing into a `FridgeStatus` dataclass, checksum. Unit-testable against captured byte fixtures.
2. **`fridge.py`** — async BLE client. Connects through Home Assistant's Bluetooth stack using `bleak` + `bleak-retry-connector`, subscribes to notify char `0x1236`, writes to `0x1235`. Exposes `async get_status()` and `async set_*()` methods. Owns reconnect logic.
3. **Coordinator + entity platforms** — `DataUpdateCoordinator` polls status every 30 s over a **persistent connection**; entities (`climate`, `sensor`, `select`, `switch`) render coordinator data and call `fridge.py` setters.

### Repo layout

```
refridge/
├── custom_components/alpicool_ble/
│   ├── __init__.py
│   ├── manifest.json          # bluetooth matcher: service_uuid 0x1234, local_name "A1-*"
│   ├── config_flow.py
│   ├── coordinator.py
│   ├── fridge.py
│   ├── protocol.py
│   ├── climate.py
│   ├── sensor.py
│   ├── select.py
│   ├── switch.py
│   ├── const.py
│   ├── strings.json
│   └── translations/en.json, de.json
├── scripts/fridge_cli.py      # live laptop test harness against the real fridge
├── tests/test_protocol.py     # pytest, fixtures = captured frames
├── hacs.json
└── README.md
```

## Entities

One HA device per fridge. All temperatures °C (protocol native); HA handles display conversion.

| Entity | Platform | Behavior |
|---|---|---|
| Fridge | `climate` | current temp, target temp, HVAC modes `off`/`cool` (fridge power), presets `Eco`/`Max` |
| Battery protection | `select` | Low / Medium / High |
| Panel lock | `switch` | control-panel lock |
| Compartment temperature | `sensor` | standalone for history/automations |
| Input voltage | `sensor`, diagnostic category | DC supply voltage |

Target-temperature min/max come from the fridge's own reported limit bytes, not hardcoded.

## Config flow

- Bluetooth discovery matcher in `manifest.json` (service UUID + local name `A1-*`) → HA shows the fridge as a discovered device; user confirms.
- Confirm step connects, optionally sends bind (cmd 0), sends query, verifies a valid status frame.
- Manual fallback step: enter MAC address.
- If the fridge requires a physical button press to accept a new client, the flow instructs the user and waits/retries.
- Unique ID = MAC address; duplicate config entries rejected.

## Set/command semantics

The Alpicool protocol's settings frame writes the full settings block (not per-field commands, aside from possible dedicated setpoint command). Setters therefore: take last known status → modify field → encode set frame → write → confirm via next status frame. Exact command IDs (set = cmd 2, possible temp-set command) verified against neftaly/esphome-alpicool, klightspeed/BrassMonkeyFridgeMonitor, and johnelliott/alpicoold sources, then validated live.

## Byte-mapping (implementation step, laptop + real fridge)

Because the observed frame (36 B) is longer than the documented single-zone layout, mapping is empirical:
1. Start from the union of the three reference repos' layouts as hypothesis.
2. Change one setting at a time (fridge panel or CLI), capture frames, diff bytes.
3. Record the confirmed map as a table in `protocol.py` docstring + README; unknown bytes documented as unknown.
4. Each confirmed behavior becomes a pytest fixture.

## Error handling

- Disconnect/out-of-range → entities `unavailable`; reconnect with exponential backoff (10 s → 5 min cap); automatic recovery.
- Commands while disconnected raise `HomeAssistantError` (visible in UI), never silently dropped.
- Phone app connected → fridge is busy (BLE is point-to-point); handled identically to out-of-range; recovers when app disconnects.
- Malformed/short frames and checksum failures are logged at debug and skipped, never crash the coordinator.

## Testing

1. **Unit:** `pytest tests/` — protocol encode/decode against captured fixtures. Runs on the laptop, no hardware.
2. **Live harness:** `scripts/fridge_cli.py` (plain bleak, no HA) — status dump, set temp, toggle eco/lock/protection against the real fridge from the Windows laptop. Used for byte-mapping and command validation before HA is involved.
3. **End-to-end:** copy `custom_components/alpicool_ble` to the HA OS Pi (Samba/SSH), restart HA, verify discovery, entities, control, and reconnect behavior in the van.

## Out of scope

- Dual-zone fridges (frame layout documented to make this addable later; zone-2 bytes recorded as unknown/reserved).
- Powerpack battery percentage entity (byte exists, reads 100 without the accessory; documented, not exposed).
- °F unit handling (protocol unit byte read but fixed to °C).
- HACS default-store submission (repo is HACS-compatible; publishing is a later, separate step).

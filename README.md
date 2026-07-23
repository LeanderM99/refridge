# Alpicool BLE Fridge — Home Assistant integration

A native Home Assistant integration for **Alpicool-protocol Bluetooth Low Energy fridge/freezers**. Many portable 12 V compressor fridges share the same BLE protocol under different brands — Alpicool, **Hyckes HyFridge**, Brass Monkey, and various rebadges — and this integration talks to them directly from a Bluetooth adapter on your Home Assistant host. No cloud, no vendor app, fully local.

> **Verified hardware:** Hyckes **HyFridge 65 Dual zone** (BLE name `A1-*`), validated end-to-end on Home Assistant OS running on a Raspberry Pi 4's onboard Bluetooth. Single-zone Alpicool models use the same frame format and are supported by the parser, but have not been tested on real hardware — reports welcome.

## Features

| Entity | Platform | Notes |
|--------|----------|-------|
| Zone 1 / Zone 2 | `climate` | Current + target temperature, `cool`/`off`, `eco`/`max` preset. Dual-zone units expose two; single-zone units expose one (named "Fridge"). |
| Zone temperature | `sensor` | Per-zone current temperature (°C). |
| Input voltage | `sensor` | Supply voltage (diagnostic). |
| Battery protection | `select` | Low / Medium / High cut-off. |
| Power | `switch` | Turns the whole appliance on/off. |
| Panel lock | `switch` | Locks the fridge's physical buttons. |

Power on/off is also exposed through the climate entity (HVAC mode), and Eco/Max through its preset. Note these are **global to the appliance**, not per zone — toggling them on one climate entity affects the whole fridge.

## Requirements

- Home Assistant with a working **Bluetooth adapter in radio range** of the fridge (onboard Pi Bluetooth, or a supported USB/proxy adapter). The `bluetooth` integration must be set up.
- The fridge accepts **only one BLE connection at a time**. The manufacturer's phone app (Hyckes/Alpicool) must be **closed/disconnected** while Home Assistant is connected, and vice-versa.

## Installation

### HACS (recommended)

1. HACS → ⋮ (top-right) → **Custom repositories**.
2. Repository: `https://github.com/LeanderM99/refridge`, type **Integration**. Add.
3. Open **Alpicool BLE Fridge** in the HACS list and click **Download**.
4. **Restart Home Assistant** (Settings → System → Restart). Custom integrations only load on restart.

### Manual

Copy `custom_components/alpicool_ble` into your Home Assistant `config/custom_components/` directory, then restart Home Assistant.

## Setup

With a Bluetooth adapter in range and the phone app closed:

- The fridge is usually **auto-discovered** — you'll get a notification under Settings → Devices & services. Click **Configure**.
- Or add it manually: **Add integration → Alpicool BLE Fridge**, then pick your fridge (`A1-…`) from the list.

That's it — the device and its entities appear automatically.

## Known limitations

- **Global controls:** power, Eco/Max mode, panel lock, and battery protection apply to the whole appliance, not per zone. On a dual-zone unit both climate entities report/set the same power and preset.
- **Zone-1 write quirk:** on the reference firmware, writing the **zone-1** target also mirrors that value into the zone-2 target byte in the *next* status read. The integration re-reads after every write, and setting zone 2 afterwards corrects it; if you script rapid zone-1 changes, re-assert zone 2 as needed.
- **Out of scope:** Powerpack battery percentage, °F display unit, `run_mode` start-delay, and temperature-correction offsets are parsed but not surfaced as entities.
- **One connection:** while HA is connected the phone app cannot connect (expected — BLE is point-to-point).
- **Night mode is not exposed over BLE.** The fridge's physical "night mode" (long-press power → display blanks, compressor drops to minimum) is handled entirely by the local controller. Verified on real hardware: the status frame is byte-for-byte identical with night mode on vs. off, and neither the vendor app nor any reference implementation exposes it — so there is nothing to read or write. The manual equates it with **Eco** ("Eco function for power saving or night mode to reduce noise"), which *is* controllable via the climate Eco preset.

## Protocol reference

This integration speaks the Alpicool serial-over-GATT protocol, reverse-engineered from public work (see Credits) and from the Hyckes Android app, then validated live.

**GATT** — service `00001234-0000-1000-8000-00805f9b34fb`; write characteristic `…1235` (write-without-response); notify characteristic `…1236`. Do **not** subscribe to `…1237` (undocumented; causes disconnects on some firmwares).

**Frame** — `FE FE | len | cmd | payload | checksum(2 bytes, big-endian)`
- `len` = number of bytes following the len field (`cmd` + `payload` + 2-byte checksum).
- `checksum` = 16-bit sum of **all** preceding bytes (header included). Some firmwares transmit `sum × 2`; both are accepted when validating.

**Commands**

| cmd | meaning | payload |
|-----|---------|---------|
| `0x00` | bind | — (optional on the reference firmware) |
| `0x01` | query status | — |
| `0x02` | set config | see below |
| `0x04` | reset | *never used by this integration* |
| `0x05` | set zone-1 target | 1 × int8 (°C) |
| `0x06` | set zone-2 target | 1 × int8 (°C) |

**Status payload** (offsets relative to the first byte after `cmd`)

| off | field | | off | field |
|----:|-------|-|----:|-------|
| 0 | locked | | 9 | temp_unit (0=°C, 1=°F) |
| 1 | powered | | 10–13 | zone-1 corrections (int8 ×4) |
| 2 | run_mode (0=Max, 1=Eco) | | 14 | zone-1 current (int8) |
| 3 | battery_saver (0=Low,1=Mid,2=High) | | 15 | battery percent |
| 4 | zone-1 target (int8) | | 16 | voltage integer part |
| 5 | zone-1 max (int8) | | 17 | voltage fractional (V = int + frac/10) |
| 6 | zone-1 min (int8) | | | **dual-zone only (payload ≥ 28):** |
| 7 | zone-1 hysteresis (int8) | | 18–21 | zone-2 target/max/min/hysteresis |
| 8 | start_delay | | 22–25 | zone-2 corrections (int8 ×4) |
| | | | 26 | zone-2 current (int8) |
| | | | 27 | running_status |
| | | | 28 | model (device-type; `3` on the HyFridge 65 Dual) |
| | | | 29 | hot_target |

**Set-config (`0x02`) — not a status echo.** Every naive "echo the status bytes back with overrides" attempt is silently ignored by the reference firmware. The real layout, taken from the app's `encodeSetOthers()` and confirmed live, for a dual-zone unit is **25 bytes**:

```
[status bytes 0..13]  (locked, powered, run_mode, battery_saver,
                       zone1 target/max/min/hyst, start_delay, unit,
                       zone1 corrections ×4)          — with your overrides
+ [status bytes 18..25]  (zone2 target/max/min/hyst + corrections ×4)
+ [status byte 29]       (hot_target)
+ [status byte 28]       (model)
+ 0x00                   (pad)
```

Single-zone units send just the first 14 bytes. Live-confirmed example — flipping Eco off on the reference fridge sends:
`fe fe 1c 02 00 01 00 00 06 08 00 02 00 00 00 00 fe 00 ec f4 ec 00 00 00 00 00 00 03 00 05 f8`

**Test vectors** (used in the unit tests)
- Dual-zone (live capture): `fefe21010001010006080002000000 00fe000264 1a05ecf4ec0000000000ed000300 076f`
- Single-zone (reference): `fefe150100010000f114ec02000000000000f3640c03056c`

**Bind** is optional on the reference firmware: a fresh, never-bound connection can query and set temperatures immediately.

## Development

Pure protocol/client logic lives in `custom_components/alpicool_ble/protocol.py` and `fridge.py` and has **no Home Assistant dependency**, so its tests run anywhere:

```bash
pip install -r requirements-dev.txt
python -m pytest tests/ -v
```

`scripts/fridge_cli.py` is a standalone BLE harness for poking a real fridge from a dev machine (`bleak` required, phone app closed):

```bash
python scripts/fridge_cli.py status
python scripts/fridge_cli.py set-temp 1 5      # zone 1 → 5 °C
python scripts/fridge_cli.py eco off           # eco / lock / saver / power on|off
python scripts/fridge_cli.py watch             # poll continuously
```

> Note: the Home Assistant test harness (`pytest-homeassistant-custom-component`) is **not** required for the protocol tests and pulls in a large dependency tree; HA-layer validation is done on a real instance.

## Credits

Protocol groundwork from the community:

- [neftaly/esphome-alpicool](https://github.com/neftaly/esphome-alpicool)
- [klightspeed/BrassMonkeyFridgeMonitor](https://github.com/klightspeed/BrassMonkeyFridgeMonitor)
- [johnelliott/alpicoold](https://github.com/johnelliott/alpicoold)

The dual-zone set-config encoding and the HyFridge 65 Dual validation are original to this project.

## Disclaimer

Not affiliated with Alpicool, Hyckes, Brass Monkey, or any manufacturer. Use at your own risk.

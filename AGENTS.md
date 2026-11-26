# refridge

Home Assistant custom integration `alpicool_ble`: local BLE control of Alpicool-protocol 12 V fridges (verified: Hyckes HyFridge 65 Dual). Distributed via HACS.
Public repo. Never commit private data: no IPs, hostnames, tokens, personal setup details.

## Layout

```
custom_components/alpicool_ble/
  protocol.py   frame encode/decode, status parsing (no HA dependency)
  fridge.py     BLE client over bleak (no HA dependency)
  coordinator.py, climate.py, sensor.py, select.py, switch.py   HA layer
  config_flow.py, strings.json, translations/{en,de}.json
  manifest.json  version lives here
scripts/fridge_cli.py   live test harness against a real fridge
tests/                  pytest for protocol.py + fridge.py
hacs.json
```

## Commands

```sh
pip install -r requirements-dev.txt
python -m pytest tests/ -v
python scripts/fridge_cli.py [--mac MAC] status|watch|set-temp ZONE TEMP|eco on|off|...   # needs BLE in range
```

HA layer has no automated tests. Validate on a real HA instance.

## Conventions

- `__init__.py` must not import `homeassistant` at module level. HA imports go inside setup functions, so tests run without HA.
- Keep `protocol.py` / `fridge.py` free of HA imports.
- New user-visible strings: update `strings.json` and both translations.
- Bump `manifest.json` `version` for releases.
- Commits: Conventional Commits (`feat:`, `docs:`, `chore:`), English.
- Protocol table in `README.md` is the reference. Update it when protocol handling changes.

## Pitfalls

- Fridge accepts one BLE connection. Close vendor app before connecting.
- Never subscribe to characteristic `…1237`: disconnects some firmwares.
- Never send cmd `0x04` (reset).
- Zone-1 target write mirrors into zone-2 byte on next read. Integration re-reads after each write.

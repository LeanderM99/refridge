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

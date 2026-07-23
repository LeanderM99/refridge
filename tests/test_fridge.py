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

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

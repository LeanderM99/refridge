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

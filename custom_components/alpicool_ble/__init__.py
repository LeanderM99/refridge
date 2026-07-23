"""Alpicool BLE fridge integration.

HA imports are deferred into the setup functions so that the pure
protocol/fridge layers (which have no Home Assistant dependency) stay
importable — and their unit tests runnable — on a dev box without HA
installed. Importing this package must not pull in `homeassistant`.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import AlpicoolConfigEntry


async def async_setup_entry(hass: HomeAssistant, entry: AlpicoolConfigEntry) -> bool:
    from .const import PLATFORMS
    from .coordinator import AlpicoolCoordinator

    coordinator = AlpicoolCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AlpicoolConfigEntry) -> bool:
    from .const import PLATFORMS

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await entry.runtime_data.fridge.disconnect()
    return unload_ok

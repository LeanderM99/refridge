from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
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
    coordinator = entry.runtime_data
    async_add_entities(
        [AlpicoolPowerSwitch(coordinator), AlpicoolLockSwitch(coordinator)]
    )


class _AlpicoolConfigSwitch(AlpicoolEntity, SwitchEntity):
    """Base for switches backed by a set-config field."""

    async def _write(self, **override: bool) -> None:
        try:
            await self.coordinator.fridge.async_set_config(**override)
        except FridgeError as err:
            raise HomeAssistantError(f"Fridge command failed: {err}") from err
        self.coordinator.async_set_updated_data(self.coordinator.fridge.status)


class AlpicoolPowerSwitch(_AlpicoolConfigSwitch):
    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_translation_key = "power"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "power")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.powered

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(powered=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(powered=False)


class AlpicoolLockSwitch(_AlpicoolConfigSwitch):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "panel_lock"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "panel_lock")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.locked

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(locked=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(locked=False)

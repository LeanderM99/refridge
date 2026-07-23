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

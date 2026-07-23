from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import BATTERY_SAVER_OPTIONS
from .coordinator import AlpicoolConfigEntry
from .entity import AlpicoolEntity
from .fridge import FridgeError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlpicoolConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([AlpicoolBatterySaverSelect(entry.runtime_data)])


class AlpicoolBatterySaverSelect(AlpicoolEntity, SelectEntity):
    _attr_options = BATTERY_SAVER_OPTIONS
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "battery_saver"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "battery_saver")

    @property
    def current_option(self) -> str:
        return BATTERY_SAVER_OPTIONS[self.coordinator.data.battery_saver]

    async def async_select_option(self, option: str) -> None:
        try:
            await self.coordinator.fridge.async_set_config(
                battery_saver=BATTERY_SAVER_OPTIONS.index(option)
            )
        except FridgeError as err:
            raise HomeAssistantError(f"Fridge command failed: {err}") from err
        self.coordinator.async_set_updated_data(self.coordinator.fridge.status)

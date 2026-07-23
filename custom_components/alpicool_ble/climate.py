from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AlpicoolConfigEntry
from .entity import AlpicoolEntity
from .fridge import FridgeError

PRESET_MAX = "max"
PRESET_ECO = "eco"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlpicoolConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    zones = len(coordinator.data.zones)
    async_add_entities(AlpicoolZoneClimate(coordinator, i, zones) for i in range(zones))


class AlpicoolZoneClimate(AlpicoolEntity, ClimateEntity):
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL]
    _attr_preset_modes = [PRESET_MAX, PRESET_ECO]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_target_temperature_step = 1.0

    def __init__(self, coordinator, zone: int, zone_count: int) -> None:
        super().__init__(coordinator, f"zone{zone + 1}")
        self._zone = zone
        self._attr_translation_key = "zone" if zone_count > 1 else "fridge"
        self._attr_translation_placeholders = {"zone": str(zone + 1)}

    @property
    def _z(self):
        return self.coordinator.data.zones[self._zone]

    @property
    def current_temperature(self) -> float:
        return float(self._z.current)

    @property
    def target_temperature(self) -> float:
        return float(self._z.target)

    @property
    def min_temp(self) -> float:
        return float(self._z.temp_min)

    @property
    def max_temp(self) -> float:
        return float(self._z.temp_max)

    @property
    def hvac_mode(self) -> HVACMode:
        return HVACMode.COOL if self.coordinator.data.powered else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction:
        return HVACAction.COOLING if self.coordinator.data.powered else HVACAction.OFF

    @property
    def preset_mode(self) -> str:
        return PRESET_ECO if self.coordinator.data.eco_mode else PRESET_MAX

    async def _call(self, coro) -> None:
        try:
            await coro
        except FridgeError as err:
            raise HomeAssistantError(f"Fridge command failed: {err}") from err
        self.coordinator.async_set_updated_data(self.coordinator.fridge.status)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        await self._call(
            self.coordinator.fridge.async_set_temp(
                self._zone, round(kwargs[ATTR_TEMPERATURE])
            )
        )

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self._call(
            self.coordinator.fridge.async_set_config(
                powered=hvac_mode == HVACMode.COOL
            )
        )

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self._call(
            self.coordinator.fridge.async_set_config(
                eco_mode=preset_mode == PRESET_ECO
            )
        )

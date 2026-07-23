from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfElectricPotential, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AlpicoolConfigEntry
from .entity import AlpicoolEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlpicoolConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        AlpicoolZoneTempSensor(coordinator, i)
        for i in range(len(coordinator.data.zones))
    ]
    entities.append(AlpicoolVoltageSensor(coordinator))
    async_add_entities(entities)


class AlpicoolZoneTempSensor(AlpicoolEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_translation_key = "zone_temperature"

    def __init__(self, coordinator, zone: int) -> None:
        super().__init__(coordinator, f"zone{zone + 1}_temperature")
        self._zone = zone
        self._attr_translation_placeholders = {"zone": str(zone + 1)}

    @property
    def native_value(self) -> int:
        return self.coordinator.data.zones[self._zone].current


class AlpicoolVoltageSensor(AlpicoolEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 1
    _attr_translation_key = "input_voltage"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "input_voltage")

    @property
    def native_value(self) -> float:
        return self.coordinator.data.voltage

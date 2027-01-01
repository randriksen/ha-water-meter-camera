"""The number on the meter. Type in what the meter shows to correct it."""
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfVolume

from .entity import MeterEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([Reading(entry.runtime_data, "reading")])


class Reading(MeterEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 99999.999
    _attr_native_step = 0.001
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS

    def _now(self):
        return None if (reading := self.meter.reading) is None else round(reading, 3)

    @property
    def native_value(self):
        return self._now()

    async def async_set_native_value(self, value: float) -> None:
        await self.meter.set_reading(value)

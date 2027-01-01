"""Is water running, and is the pointer seen."""
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory

from .entity import MeterEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([Running(entry.runtime_data, "running"), Seen(entry.runtime_data, "seen")])


class Running(MeterEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def _now(self):
        return self.meter.running

    @property
    def available(self) -> bool:
        return self.meter.watching

    @property
    def is_on(self):
        return self._now()


class Seen(MeterEntity, BinarySensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def _now(self):
        return self.meter.watching

    @property
    def is_on(self):
        return self._now()

    @property
    def extra_state_attributes(self):
        return {"score": round(self.meter.score, 2), "camera_moved": [round(v) for v in self.meter.reader.moved]}

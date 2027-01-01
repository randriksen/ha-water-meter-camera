"""Is water running, and is the pointer seen."""
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory

from .entity import MeterEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([Running(entry.runtime_data, "running"), Seen(entry.runtime_data, "seen"), Leak(entry.runtime_data, "leak")])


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
        return self.meter.watching, round(self.meter.score, 1), tuple(round(v) for v in self.meter.reader.moved)

    @property
    def is_on(self):
        return self.meter.watching

    @property
    def extra_state_attributes(self):
        return {"score": round(self.meter.score, 2), "camera_moved": [round(v) for v in self.meter.reader.moved]}


class Leak(MeterEntity, BinarySensorEntity):
    """Signs of a leak. The count alone can not prove one."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def _now(self):
        return tuple((reason, round(rate, 1)) for reason, rate in self.meter.leaks.found.items())

    @property
    def available(self) -> bool:
        return self.meter.watching

    @property
    def is_on(self):
        return bool(self._now())

    @property
    def extra_state_attributes(self):
        found = self._now()
        return {"signs": [reason for reason, _ in found], "litres_an_hour": max((rate for _, rate in found), default=None)}

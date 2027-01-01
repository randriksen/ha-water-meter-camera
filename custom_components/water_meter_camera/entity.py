"""Shared entity parts."""
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .meter import Meter


class MeterEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, meter: Meter, key: str) -> None:
        self.meter = meter
        self._attr_unique_id = f"{meter.entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, meter.entry.entry_id)}, name=meter.entry.title)
        self._shown = None

    def _now(self):
        raise NotImplementedError

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.meter.listen(self._tick))

    def _tick(self) -> None:
        if (now := (self.available, self._now())) != self._shown:
            self._shown = now
            self.async_write_ha_state()

"""Counts water by watching the turning pointer of a water meter with a camera."""
from __future__ import annotations

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant

from .meter import Meter, MeterEntry

PLATFORMS = [Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SELECT, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: MeterEntry) -> bool:
    meter = entry.runtime_data = Meter(hass, entry)
    await meter.load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def stop(_event) -> None:
        await meter.save()

    async def changed(hass: HomeAssistant, entry: MeterEntry) -> None:
        await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop))
    entry.async_on_unload(entry.add_update_listener(changed))
    entry.async_create_background_task(hass, meter.watch(), "water meter camera")
    entry.async_create_background_task(hass, meter.ticker(), "water meter ticker")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MeterEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.save()
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: MeterEntry) -> None:
    await Meter.remove(hass, entry.entry_id)

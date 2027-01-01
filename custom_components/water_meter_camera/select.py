"""The last ten uses of water, each with a menu to say what it really was, so that the guesses get better."""
from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .entity import MeterEntity
from .uses import SLOTS


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    if entry.runtime_data.logging:
        async_add_entities([Recent(entry.runtime_data, i) for i in range(SLOTS)])


class Recent(MeterEntity, SelectEntity):
    """Keeps the same use until ten newer ones have come, so that a new one cannot slip in under the finger."""

    def __init__(self, meter, slot: int) -> None:
        super().__init__(meter, "recent")
        self._attr_unique_id = f"{meter.entry.entry_id}_recent_{slot + 1}"
        self._attr_translation_placeholders = {"number": str(slot + 1)}
        self._attr_options = meter.uses.kinds
        self._slot = slot

    def _now(self):
        return dict(use) if (use := self.meter.uses.slot(self._slot)) else None

    @property
    def available(self) -> bool:
        return self._now() is not None

    @property
    def current_option(self):
        return use["kind"] if (use := self._now()) and use["kind"] in self.options else None

    @property
    def extra_state_attributes(self):
        if not (use := self._now()):
            return None
        seconds = use["seconds"]
        when = dt_util.as_local(dt_util.utc_from_timestamp(use["start"])) if "start" in use else None
        day = "" if when is None or when.date() == dt_util.now().date() else when.strftime("%d.%m ")
        clock = f"{day}{when.strftime('%H:%M')}" if when else use["day"]
        lasted = f"{seconds} s" if seconds < 90 else f"{seconds / 60:.0f} min"
        return {"summary": f"{clock} \u00b7 {use['litres']:.1f} L \u00b7 {lasted}", "number": use["n"], "litres": use["litres"], "flow": use["flow"], "sure": use["sure"]}

    async def async_select_option(self, option: str) -> None:
        if (use := self.meter.uses.slot(self._slot)) is None:
            raise HomeAssistantError("There is no use of water here yet")
        await self.meter.correct(use, option)

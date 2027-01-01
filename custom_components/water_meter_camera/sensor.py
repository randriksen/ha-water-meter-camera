"""Litres, flow and what the water was used for."""
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfVolume, UnitOfVolumeFlowRate
from homeassistant.util import slugify

from .entity import MeterEntity
from .uses import FIXED


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    m = entry.runtime_data
    new = [Used(m, "used"), Flow(m, "flow"), Shown(m, "meter"), Period(m, "today", "day"), Period(m, "month", "month")]
    if m.logging:
        new += [LastUse(m, "last_use"), *(ByKind(m, kind) for kind in m.uses.kinds)]
        new += [LastRun(m, a) for a in m.appliances if a.runs]
    async_add_entities(new)


class Litres(MeterEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.WATER
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_suggested_display_precision = 1

    @property
    def native_value(self):
        return self._now()


class Used(Litres):
    """The one for the Energy dashboard. Never goes down."""

    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def _now(self):
        return round(self.meter.litres, 2)


class Period(Litres):
    """Litres today or this month."""

    def __init__(self, meter, key: str, period: str) -> None:
        super().__init__(meter, key)
        self._period = period

    def _now(self):
        return round(self.meter.since(self._period), 2)


class ByKind(Litres):
    """Litres for one kind of use. Can go down when a guess is corrected, so it is a plain total."""

    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 0

    def __init__(self, meter, kind: str) -> None:
        super().__init__(meter, "use_" + slugify(kind))
        if kind not in FIXED:
            self._attr_translation_key = None
            self._attr_name = kind
        self._kind = kind

    def _now(self):
        return round(self.meter.uses.totals[self._kind], 1)

    @property
    def extra_state_attributes(self):
        return self.meter.uses.typical(self._kind)


class Flow(MeterEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.VOLUME_FLOW_RATE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfVolumeFlowRate.LITERS_PER_MINUTE
    _attr_suggested_display_precision = 1

    def _now(self):
        return None if (flow := self.meter.flow) is None else round(flow, 1 if flow >= 1 else 2)

    @property
    def available(self) -> bool:
        return self.meter.watching

    @property
    def native_value(self):
        return self._now()


class Shown(MeterEntity, SensorEntity):
    """What the meter itself shows, once its number has been typed in."""

    _attr_device_class = SensorDeviceClass.WATER
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_suggested_display_precision = 3

    def _now(self):
        return None if (reading := self.meter.reading) is None else round(reading, 3)

    @property
    def native_value(self):
        return self._now()

    @property
    def extra_state_attributes(self):
        r, w = self.meter.reading_, self.meter.wheels
        return {"wheels_show": round(w.shown * w.step, 3) if w else None, "wheels_read": "".join("x" if c else "-" for c in w.clear) if w else None, "can_lack_litres": round(r.loose + r.missed), **(self.meter.corrected or {})}


class LastUse(MeterEntity, SensorEntity):
    """What the newest use of water probably was, with the latest ones as a list."""

    _unrecorded_attributes = frozenset({"latest"})

    def _now(self):
        return dict(log[-1]) if (log := self.meter.uses.log) else None

    @property
    def native_value(self):
        return use["kind"] if (use := self._now()) else None

    @property
    def extra_state_attributes(self):
        return {**(self._now() or {}), "latest": self.meter.uses.log[:-26:-1]}


class LastRun(MeterEntity, SensorEntity):
    """Litres in an appliance's newest run, with what the plug showed and the likely programs."""

    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _unrecorded_attributes = frozenset({"programs"})

    def __init__(self, meter, appliance) -> None:
        super().__init__(meter, "last_run")
        self._attr_unique_id = f"{meter.entry.entry_id}_run_{slugify(appliance.name)}"
        self._attr_translation_placeholders = {"name": appliance.name}
        self._runs = appliance.runs

    def _now(self):
        return dict(self._runs.log[-1]) if self._runs.log else None

    @property
    def native_value(self):
        return run["litres"] if (run := self._now()) else None

    @property
    def extra_state_attributes(self):
        return {**{k: v for k, v in (self._now() or {}).items() if k != "litres"}, "programs": self._runs.programs()[:12]}

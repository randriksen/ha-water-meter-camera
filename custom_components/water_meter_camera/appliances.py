"""Anything in the house that uses water and has a sensor: a plug with power, an on/off state, a valve, or its own water meter."""
from __future__ import annotations

from math import inf

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant, State, split_entity_id
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util.unit_conversion import PowerConverter, VolumeConverter

from .runs import ON, Runs

ON_STATES = {"on", "running", "run", "in_use", "true", "program_running", "active", "open", "opening", "filling",
             "wash", "washing", "main_wash", "pre_wash", "rinse", "rinsing"}
HOLD = 40  # seconds a machine still counts as on, because a use is not finished before the water has been still for a while
FILL = 25  # litres, a machine that runs seldom takes more at once


def how(state: State | None, entity: str) -> str:
    """What the entity can tell."""
    if split_entity_id(entity)[0] == "valve":
        return "valve"
    a = state.attributes if state else {}
    unit, kind = a.get("unit_of_measurement"), a.get("device_class")
    if unit in PowerConverter.VALID_UNITS:
        return "power"
    if kind == SensorDeviceClass.VOLUME_FLOW_RATE:
        return "flow"
    if unit in VolumeConverter.VALID_UNITS and kind != SensorDeviceClass.GAS:
        return "water"
    return "state"


def suggest_name(hass: HomeAssistant, entity: str) -> str:
    entry = er.async_get(hass).async_get(entity)
    device = dr.async_get(hass).async_get(entry.device_id) if entry and entry.device_id else None
    if device and (name := device.name_by_user or device.name):
        return name
    state = hass.states.get(entity)
    return state.name if state else split_entity_id(entity)[1].replace("_", " ").capitalize()


class Appliance:
    def __init__(self, hass: HomeAssistant, entity: str, name: str, how: str, runs: dict | None = None) -> None:
        self.hass, self.entity, self.name, self.how = hass, entity, name, how
        self.runs = Runs(runs) if how == "power" else None
        self.litres = 0.0  # by its own measure, since the start
        self._was: float | None = None
        self._on = -inf

    def _number(self, state: State | None) -> float | None:
        try:
            value = float(state.state)
        except (AttributeError, ValueError):
            return None
        return value if abs(value) < inf else None

    def poll(self, now: float) -> bool:
        """Look at the sensor. True when a run was finished."""
        state = self.hass.states.get(self.entity)
        if self.how in ("state", "valve"):
            if state and state.state.lower() in ON_STATES:
                self._on = now
            return False
        value = self._number(state)
        unit = state.attributes.get("unit_of_measurement") if state else None
        if self.how == "power":
            watts = PowerConverter.convert(value, unit, "W") if value is not None and unit in PowerConverter.VALID_UNITS else None
            return self.runs.power(now, watts)
        if value is None:
            return False
        if self.how == "flow":
            if value > 0:
                self._on = now
        elif unit in VolumeConverter.VALID_UNITS:
            value = VolumeConverter.convert(value, unit, "L")
            if self._was is not None and value > self._was:
                self.litres += value - self._was
            self._was = value  # a counter that starts again, each day or each run, just goes down
        return False

    def most(self, now: float) -> float:
        """The most litres one use of it can be. 0 when it is off."""
        if self.how == "power":
            return FILL if self.runs.takes_water(now) else 0
        if self.how == "state":
            return FILL if now - self._on <= HOLD else 0
        return inf if self._on == now else 0  # a valve opens and closes at once, and the log is cut right there

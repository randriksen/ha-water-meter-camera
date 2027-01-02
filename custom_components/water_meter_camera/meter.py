"""Watches the meter and keeps the count."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .appliances import Appliance
from .const import CONF_APPLIANCES, CONF_CAMERA, CONF_FORGET, CONF_LITRES, CONF_LOG, CONF_MODEL, CONF_PLACES, CONF_READING, CONF_WHEELS, DOMAIN
from .counter import STILL, Counter
from .leaks import Leaks
from .reader import CLEAR, Reader
from .reading import Reading, last_place, number_typed
from .source import TROUBLE, pictures
from .uses import Uses
from .wheels import Wheels

_LOGGER = logging.getLogger(__name__)
LOST_AFTER = 30  # seconds without a clear pointer
GAP = 10  # seconds without counting, after which water can have run unseen
LOOK_EVERY = 2  # seconds between looks at the number wheels

type MeterEntry = ConfigEntry[Meter]


class Meter:
    def __init__(self, hass: HomeAssistant, entry: MeterEntry) -> None:
        self.hass, self.entry = hass, entry
        self.per_turn: float = entry.data[CONF_LITRES]
        self.reader = Reader(entry.data[CONF_MODEL])
        self.counter = Counter()
        self.litres = 0.0
        self.leaks = Leaks(self.per_turn)
        self.reading_ = Reading()
        self.wheels: Wheels | None = None
        self.corrected: dict | None = None  # the last time the wheels showed that water had been missed
        self._seen = 0.0  # when the pointer was last seen, on the wall clock
        self._wheels_looked, self._fresh = 0.0, False
        self._added = 0.0
        self.periods: dict[str, list] = {}  # day and month: which one, and the count when it began
        self.score = 0.0
        self.logging: bool = entry.options.get(CONF_LOG, False)
        self.uses = Uses([])
        self.appliances: list[Appliance] = []
        self._good = self._told = self._looked = 0.0
        self._store: Store[dict] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._wheel_store: Store[dict] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.wheels")
        self._log_store: Store[dict] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.uses")
        self._listeners: set[Callable[[], None]] = set()
        self._recorders: set[Callable[[bytes], None]] = set()

    async def load(self) -> None:
        if data := await self._store.async_load():
            self.litres, self.periods = data["litres"], data["periods"]
            self.reading_ = Reading(**data["reading"])
            self._seen, self.corrected = data["seen"], data["corrected"]
            # a pointer that was learned again has a new zero, so the old angle means nothing
            same = data["model"] == self._model_id()
            self.counter = Counter(angle=data["angle"] if same else None)
            if same:
                self.reader = Reader(self.entry.data[CONF_MODEL], data.get("moved"))
        elif (reading := self.entry.data.get(CONF_READING)) is not None:
            self.reading_.typed(reading, 0.0, last_place(reading))
        if wheels := self.entry.data.get(CONF_WHEELS):
            known = await self._wheel_store.async_load() or {}
            self.wheels = Wheels(wheels, known)
            if known.get("found") != wheels["found"]:  # found a moment ago, so the number that was typed then counts
                self.reading_.typed(*number_typed(wheels["number"], wheels["decimals"], self.litres))
                self.wheels = Wheels(wheels, {"own": wheels["own"]})
        if self.logging:
            o = self.entry.options
            log = await self._log_store.async_load() or {}
            runs = log.get("runs", {})
            self.appliances = [Appliance(self.hass, a["entity"], a["name"], a["how"], runs.get(a["entity"])) for a in o.get(CONF_APPLIANCES, [])]
            self.uses = Uses(o.get(CONF_PLACES, []), log.get("uses"), [a.name for a in self.appliances], unit=self.per_turn, forget=o.get(CONF_FORGET, True), day=_day)

    def _model_id(self) -> list:
        m = self.entry.data[CONF_MODEL]
        return [m["size"], m["center"], m["direction"]]

    def _data(self) -> dict:
        return {"litres": self.litres, "reading": self.reading_.data(), "seen": self._seen, "corrected": self.corrected, "periods": self.periods, "angle": self.counter.state()["angle"], "model": self._model_id(), "moved": self.reader.moved}

    def _log_data(self) -> dict:
        return {"uses": self.uses.data(), "runs": {a.entity: a.runs.data() for a in self.appliances if a.runs}}

    async def save(self) -> None:
        await self._store.async_save(self._data())
        if self.wheels:
            await self._wheel_store.async_save(self._wheel_data())
        if self.logging:
            await self._log_store.async_save(self._log_data())

    def _wheel_data(self) -> dict:
        return {**self.wheels.data(), "found": self.entry.data[CONF_WHEELS]["found"]}

    @staticmethod
    async def remove(hass: HomeAssistant, entry_id: str) -> None:
        for end in ("", ".uses", ".wheels"):
            await Store(hass, 1, f"{DOMAIN}.{entry_id}{end}").async_remove()

    def _poll(self) -> None:
        """Look at the appliances, and save when one has finished a run."""
        now = time.time()
        if any([a.poll(now) for a in self.appliances]):
            self._log_store.async_delay_save(self._log_data, 5)

    @property
    def watching(self) -> bool:
        return self._good > 0 and time.monotonic() - self._good < LOST_AFTER

    @property
    def flow(self) -> float | None:
        """Litres a minute."""
        return self.counter.flow(time.monotonic()) * self.per_turn if self.watching else None

    @property
    def running(self) -> bool | None:
        return self.counter.moved(time.monotonic(), 60) >= STILL if self.watching else None

    @property
    def reading(self) -> float | None:
        """Cubic metres, as the meter itself shows."""
        return self.reading_.value(self.litres)

    async def set_reading(self, m3: float) -> None:
        self.reading_.typed(m3, self.litres, last_place(m3))
        if self.wheels:
            self.wheels.typed(m3)
        await self.save()
        self.tell()

    def since(self, period: str) -> float:
        """Litres this day or month."""
        now = dt_util.now()
        key = now.strftime("%Y-%m-%d" if period == "day" else "%Y-%m")
        old = self.periods.get(period)
        if old is None or old[0] != key:
            self.periods[period] = old = [key, self.litres]
        return self.litres - old[1]

    async def correct(self, use: dict, kind: str) -> None:
        self.uses.correct(use, kind)
        await self._log_store.async_save(self._log_data())
        self.tell()

    @callback
    def listen(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    @callback
    def record(self, cb: Callable[[bytes], None]) -> Callable[[], None]:
        """Also give the pictures to somebody else. Some cameras only allow one viewer."""
        self._recorders.add(cb)
        return lambda: self._recorders.discard(cb)

    @callback
    def tell(self) -> None:
        for cb in list(self._listeners):
            cb()

    async def ticker(self) -> None:
        """Update the entities at a calm pace, and keep the count on disk."""
        saved, beat = (self.litres, self.reader.moved), 0
        while True:
            await asyncio.sleep(5)
            self._poll()
            self.look_for_leaks()
            self.tell()
            beat += 1
            if beat % 12 == 0 and (self.litres, self.reader.moved) != saved:
                saved = (self.litres, self.reader.moved)
                self._store.async_delay_save(self._data, 1)

    def look_for_leaks(self) -> None:
        if self.watching:
            now = time.time()
            self.leaks.add(now, self.litres - self._added, any(a.most(now) for a in self.appliances))

    def _count(self, angle: float) -> None:
        now, wall = time.monotonic(), time.time()
        if self._seen and wall - self._seen > GAP:
            self.reading_.gap(wall - self._seen)
            if self.wheels:
                self.wheels.broken()
        self._seen = wall
        was = self.counter.turns
        self.counter.add(now, angle)
        self._good = now
        new = (self.counter.turns - was) * self.per_turn
        self.litres += new
        if self._fresh:
            self._check_wheels()
        if self.logging and self._use():
            self._log_store.async_delay_save(self._log_data, 5)
            self.tell()
        elif new > 0 and now - self._told >= 2:
            self._told = now
            self.tell()

    def _use(self) -> bool:
        """Give the log the new count. True when a use was finished."""
        self._poll()
        now = time.time()
        on = {a.name: most for a in self.appliances if (most := a.most(now))}
        own = {a.name: a.litres for a in self.appliances if a.how == "water"}
        if not self.uses.add(now, self.litres - self._added, on, own):
            return False
        use = self.uses.finished
        for a in self.appliances:
            if a.runs and a.name == use["kind"]:
                a.runs.water(use["litres"])
        return True

    def _see(self, jpeg: bytes) -> tuple[float, float]:
        seen = self.reader.read(jpeg)
        if (now := time.monotonic()) - self._looked >= 1:
            self._looked = now
            self.reader.follow()
        if self.wheels and self.reading_.offset is not None and seen[1] >= CLEAR and now - self._wheels_looked >= LOOK_EVERY:
            self._wheels_looked, self._fresh = now, True
            self.wheels.look(self.reader.picture, self.reader.moved)
        return seen

    def _check_wheels(self) -> None:
        """Compare the count with the number wheels, and add water that ran while nobody was counting."""
        self._fresh = False
        new = self.wheels.check(self.litres, self.reading_.most(self.litres, self.wheels.step))
        if new is None:
            if self.wheels.adjust(self.reading if self.reading_.exact else None, self.litres):
                self._wheel_store.async_delay_save(self._wheel_data, 1)
            return
        number, turned = new
        m3 = number * self.wheels.step
        ran = self.reading_.turned(m3, turned) if turned is not None else self.reading_.shows(m3, self.wheels.step, self.litres)
        if ran > 0:
            self.litres += ran
            self._added += ran
            self.corrected = {"corrected_at": dt_util.now().isoformat(timespec="seconds"), "corrected_litres": round(ran, 1)}
            _LOGGER.info("The number wheels show that %.0f litres ran while the meter was not watched", ran)
        self._store.async_delay_save(self._data, 1)
        self._wheel_store.async_delay_save(self._wheel_data, 1)
        self.tell()

    async def watch(self) -> None:
        wait, failed = 5, False
        while True:
            try:
                async for jpeg in pictures(self.hass, self.entry.data[CONF_CAMERA]):
                    for cb in list(self._recorders):
                        cb(jpeg)
                    angle, self.score = await self.hass.async_add_executor_job(self._see, jpeg)
                    if self.score >= CLEAR:
                        self._count(angle)
                    if failed:
                        _LOGGER.info("The water meter camera is back")
                    wait, failed = 5, False
                reason = "the video ended"
            except TROUBLE as err:
                reason = type(err).__name__  # not the text, which can hold the camera's address
            if not failed:
                _LOGGER.warning("Lost the water meter camera (%s), trying again", reason)
                failed = True
            await asyncio.sleep(wait)
            wait = min(wait * 2, 60)


def _day(stamp: float) -> str:
    return dt_util.as_local(dt_util.utc_from_timestamp(stamp)).strftime("%Y-%m-%d")

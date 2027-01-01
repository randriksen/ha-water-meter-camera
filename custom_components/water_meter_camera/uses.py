"""Cuts the count into separate uses of water and guesses what each one was. No Home Assistant code in here."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
from math import inf, log
from statistics import median
from time import gmtime, strftime

FIXED = ["Shower", "Tap", "Several at once", "Other", "Unknown"]
SLOTS = 10  # the newest uses can be corrected, each keeps its slot until ten newer ones have come
NO_LESSON = ["Several at once", "Other", "Unknown"]
MACHINE_LEAST = 0.5  # litres, less than this is somebody at a tap while a machine runs
SHOWER_FLOW = (4, 16)  # litres a minute, until a real shower has been named
VALVE_LATE = 10  # seconds that the news about a valve can be behind the water
QUIET = 20  # seconds without water that end a use
KEEP_TIME = 3600  # seconds after which the time of day can be dropped
STEP = 0.02  # turns of the pointer that count as water running
SMALLEST = 0.05  # turns, less is not logged
KEEP = 3000


def guess(use: dict, examples: list[dict], on: dict[str, float], own: dict[str, float]) -> tuple[str, bool]:
    """Return (kind, fairly sure). on: what is running, and the most litres it takes at once. own: litres that things measured themselves."""
    litres, flow, seconds = use["litres"], use["flow"], use["seconds"]
    if own and (most := max(own, key=own.get)) and own[most] > 0.1 * litres:
        return (most, True) if own[most] > 0.75 * litres else ("Several at once", True)
    valves = [name for name, most in on.items() if most == inf]
    if valves:
        return (valves[0], True) if len(valves) == 1 else ("Several at once", True)
    best = None
    for e in examples:
        if min(litres, e["litres"]) > 1.5:
            a, b = abs(log(litres / e["litres"])) / 0.25, abs(log(flow / e["flow"])) / 0.15
            if a < 1 and b < 1 and (use["steady"] or on) and (best is None or a + b < best[0]):
                best = (a + b, e["kind"])
    if best:
        return best[1], best[0] < 1
    fits = [name for name, most in on.items() if MACHINE_LEAST < litres < most]
    if fits:
        return fits[0], len(fits) == 1
    if litres >= 15 and seconds >= 90:
        showers = [e["flow"] for e in examples if e["kind"] == "Shower"]
        if any(abs(log(flow / f)) < 0.35 for f in showers):
            return "Shower", use["steady"]
        if not showers and use["steady"] and SHOWER_FLOW[0] < flow < SHOWER_FLOW[1]:
            return "Shower", False
    if on and litres > MACHINE_LEAST:
        return next(iter(on)), False
    if litres < 3:
        return "Tap", True
    return "Unknown", False


class Uses:
    """Keeps the log."""

    def __init__(self, places: list[str], data: dict | None = None, appliances: list[str] | None = None, unit: float = 1.0, forget: bool = True, day: Callable[[float], str] = lambda t: strftime("%Y-%m-%d", gmtime(t))) -> None:
        data = data or {}
        self.appliances = appliances or []  # one record per run, from several fills
        self.kinds = [*dict.fromkeys(["Shower", *places, *self.appliances, *FIXED])]
        self._unit, self._forget, self._day = unit, forget, day
        self.log: list[dict] = data.get("log", [])
        self.learned: list[dict] = data.get("learned", [])
        self.totals: dict[str, float] = {k: 0.0 for k in self.kinds} | data.get("totals", {})
        self._recent: deque[tuple[float, float]] = deque()
        self._open: list[tuple[float, float]] | None = None
        self._moved = self._mark = 0.0
        self._own: dict[str, float] = {}
        self._valves: dict[str, float] = {}  # open now
        self._closed: dict[str, float] = {}  # closed when this use began, so its last drops belong to them
        self.finished: dict | None = None  # the newest use on its own, before an appliance's fills are added up

    def data(self) -> dict:
        return {"log": self.log, "learned": self.learned, "totals": self.totals}

    def add(self, now: float, litres: float, on: dict[str, float], own: dict[str, float] | None = None) -> bool:
        """Take the count at this moment, and what the appliances' own counts show. True when a use was finished."""
        own = own or {}
        valves = {name: most for name, most in on.items() if most == inf}
        if valves != self._valves:
            before, self._valves = self._valves, valves
            if self._open is not None and (before or now - self._open[0][0] > VALVE_LATE):
                mark = self._mark
                done = self.finish({**{k: v for k, v in on.items() if v != inf}, **before}, own)
                self._open, self._own, self._closed = [(now, mark)], own, {} if valves else before
                self._moved, self._mark = now, mark
                return done
        if self._open is None:
            self._recent.append((now, litres))
            while len(self._recent) > 2 and self._recent[0][0] < now - 5:
                self._recent.popleft()
            first = self._recent[0][1]
            if litres - first >= STEP * self._unit:
                still = [p for p in self._recent if p[1] - first < STEP * self._unit / 4]
                self._open = [p for p in self._recent if p[0] >= still[-1][0]]
                self._moved, self._mark = now, litres
            else:
                self._own = own
            return False
        if now - self._open[-1][0] >= 1:
            self._open.append((now, litres))
        if litres - self._mark >= STEP * self._unit:
            self._moved, self._mark = now, litres
        if now - self._moved > QUIET:
            return self.finish(on, own)
        return False

    def finish(self, on: dict[str, float], own: dict[str, float] | None = None) -> bool:
        pts, self._open = self._open, None
        closed, self._closed = self._closed, {}
        self._recent.clear()
        if not pts:
            return False
        pts = [p for p in pts if p[0] <= self._moved + 0.5]
        litres = self._mark - pts[0][1]
        if litres < SMALLEST * self._unit or len(pts) < 2:
            return False
        seconds = max(1.0, self._moved - pts[0][0])
        if seconds <= VALVE_LATE:
            on = {**on, **closed}
        speeds = []
        for i, (t, v) in enumerate(pts):
            j = next((j for j in range(i + 1, len(pts)) if pts[j][0] - t >= 4), None)
            if j:
                speeds.append((pts[j][1] - v) * 60 / (pts[j][0] - t))
        speeds = [s for s in speeds if s > 0.1]
        flow = median(speeds) if len(speeds) > 2 else litres * 60 / seconds
        middle = speeds[1:-1]
        steady = len(middle) > 2 and sum(abs(s / flow - 1) < 0.25 for s in middle) / len(middle) > 0.75
        use = {"start": round(pts[0][0]), "seconds": round(seconds), "litres": round(litres, 2), "flow": round(flow, 1), "steady": steady}
        use["kind"], use["sure"] = guess(use, [e for e in self.learned if e["kind"] in self.kinds and (e["kind"] not in self.appliances or e["kind"] in on)], on,
                                         {k: v - self._own.get(k, v) for k, v in (own or {}).items()})
        self.finished = dict(use)
        self.totals[use["kind"]] += use["litres"]
        if use["kind"] in self.appliances or closed and seconds <= VALVE_LATE:
            for old in reversed(self.log[-20:]):
                if old["kind"] == use["kind"] and "start" in old and use["start"] - old["start"] - old["seconds"] < 5400:
                    old["litres"] = round(old["litres"] + use["litres"], 2)
                    old["seconds"] = use["start"] + use["seconds"] - old["start"]
                    old["fills"] = old.get("fills", 1) + 1
                    return True
        use["n"] = self.log[-1]["n"] + 1 if self.log else 0
        self.log.append(use)
        self._forget_times(now=use["start"])
        del self.log[:-KEEP]
        return True

    def _forget_times(self, now: float) -> None:
        """Older uses keep only their date. The ones that can still be corrected keep their time."""
        if not self._forget:
            return
        for old in self.log[:-SLOTS]:
            if "start" in old and now - old["start"] - old["seconds"] > (5400 if old["kind"] in self.appliances else KEEP_TIME):
                old["day"] = self._day(old.pop("start"))

    def slot(self, slot: int) -> dict | None:
        return next((u for u in self.log[: -SLOTS - 1 : -1] if u["n"] % SLOTS == slot), None)

    def correct(self, use: dict, kind: str) -> None:
        """The person says what a use was. Remembered, so that the next one like it is recognised."""
        self.totals[use["kind"]] = max(0.0, self.totals[use["kind"]] - use["litres"])
        self.totals[kind] += use["litres"]
        use.update(kind=kind, sure=kind != "Unknown", told=kind != "Unknown")
        self.learned = [e for e in self.learned if e.get("n") != use["n"]]
        if kind not in NO_LESSON and use.get("fills", 1) == 1:
            self.learned.append({**{k: use[k] for k in ("kind", "litres", "flow", "n")}})
            del self.learned[:-200]

    def typical(self, kind: str) -> dict:
        own = [u for u in self.log if u["kind"] == kind]
        if not own:
            return {"times": 0}
        return {"times": len(own), "typical_litres": round(median(u["litres"] for u in own), 1), "typical_flow": round(median(u["flow"] for u in own), 1),
                "typical_minutes": round(median(u["seconds"] for u in own) / 60, 1)}

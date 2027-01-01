"""Follows an appliance's plug, adds the water it took and sorts the runs into likely programs. No Home Assistant code in here."""
from __future__ import annotations

from math import log
from statistics import median

ON = 5.0  # watts
PAUSE = 600  # seconds below ON that end a run, because machines pause between steps
SHORTEST = 600
WORKING = 60  # watts, a washing machine that only turns the clothes now and then after the last spin stays below this
RESTING = 600  # seconds below WORKING after which water is not the run's. Long enough for a cold rinse in a dishwasher
KEEP = 500


def alike(a: dict, b: dict) -> float | None:
    """How different two runs are, or None when they are not the same program. Water counts only when both have it."""
    parts = [abs(log(a["minutes"] / b["minutes"])) / 0.15, abs(a["kwh"] - b["kwh"]) / max(0.06, 0.3 * max(a["kwh"], b["kwh"]))]
    if a.get("litres") and b.get("litres"):
        parts.append(abs(log(a["litres"] / b["litres"])) / 0.3)
    return None if max(parts) > 1 else sum(parts) / len(parts)


class Runs:
    def __init__(self, data: dict | None = None) -> None:
        self.log: list[dict] = (data or {}).get("log", [])
        self._run: dict | None = None
        self._last: tuple[float, float] | None = None

    def data(self) -> dict:
        return {"log": self.log}

    def running(self, now: float) -> bool:
        return self._run is not None and now - self._run["end"] < PAUSE

    def takes_water(self, now: float) -> bool:
        """False in the slow turning that can end a wash."""
        return self.running(now) and now - self._run["worked"] < RESTING

    def water(self, litres: float) -> None:
        """A fill that belongs to the run that is on."""
        if self._run:
            self._run["litres"] += litres
            self._run["fills"] += 1

    def power(self, now: float, watts: float | None) -> bool:
        """Take the plug's power at this moment. True when a run was finished."""
        if self._last and self._run and now - self._last[0] < 120:
            self._run["wh"] += self._last[1] * (now - self._last[0]) / 3600
        self._last = (now, watts or 0.0)
        if watts is not None and watts > ON:
            if self._run is None:
                self._run = {"start": now, "wh": 0.0, "top": 0.0, "litres": 0.0, "fills": 0, "worked": now}
            self._run.update(end=now, top=max(self._run["top"], watts))
            if watts >= WORKING:
                self._run["worked"] = now
        elif self._run and now - self._run["end"] >= PAUSE:
            run, self._run = self._run, None
            if run["end"] - run["start"] < SHORTEST:
                return False
            self.log.append({"start": round(run["start"]), "minutes": round((run["end"] - run["start"]) / 60), "kwh": round(run["wh"] / 1000, 2),
                             "top_watts": round(run["top"]), "litres": round(run["litres"], 1) or None, "fills": run["fills"] or None})
            del self.log[:-KEEP]
            return True
        return False

    def programs(self) -> list[dict]:
        """Groups of runs that look the same, the most common first."""
        groups: list[list[dict]] = []
        for w in self.log:
            best = None
            for g in groups:
                d = [alike(w, o) for o in g]
                if None not in d and (best is None or sum(d) / len(d) < best[0]):
                    best = (sum(d) / len(d), g)
            best[1].append(w) if best else groups.append([w])
        out = []
        for g in sorted(groups, key=len, reverse=True):
            wet = [w["litres"] for w in g if w.get("litres")]
            out.append({"times": len(g), "minutes": round(median(w["minutes"] for w in g)), "kwh": round(median(w["kwh"] for w in g), 2),
                        "litres": round(median(wet), 1) if wet else None, "measured_with_water": len(wet), "last": max(w["start"] for w in g)})
        return out

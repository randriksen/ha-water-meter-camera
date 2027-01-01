"""Looks for signs of a leak in the count. No Home Assistant code in here, and nothing is kept for longer than a day."""
from __future__ import annotations

from collections import deque
from statistics import median

DAY, HOUR = 86400, 3600
EVERY = 300  # seconds between the points that are kept
GAP = 900  # seconds without counting that make an hour useless
MOVES = 0.1  # turns of the pointer in an hour, less is the camera's own noise
RUNS = 2 * HOUR  # water that runs for this long without a break
BREAK = 120  # seconds without water that is a break
STEP = 0.02  # turns that count as water running
QUIET = 20  # seconds without water that end a refill
LOOK_BACK = 4 * HOUR
TIMES, ALIKE = 8, 0.15  # refills in a row, and how much their size can differ
SIZE = (0.2, 6.0)  # litres in each
APART = (90, 2400)  # seconds between refills


class Leaks:
    def __init__(self, unit: float = 1.0) -> None:
        self._unit = unit  # litres for one turn
        self._points: deque[tuple[float, float]] = deque()
        self._last: tuple[float, float] | None = None
        self._mark = 0.0
        self._moved: float | None = None
        self._since: float | None = None  # water has run since then
        self._began: tuple[float, float] | None = None
        self._refills: deque[tuple[float, float]] = deque()
        self.found: dict[str, float] = {}  # reason: litres an hour

    def add(self, now: float, litres: float, known: bool = False) -> bool:
        """Take the count, every few seconds while the pointer is seen. known: a machine or a valve that uses water is on. True when something changed."""
        if self._last and not 0 <= now - self._last[0] < GAP:
            self._since = self._began = self._moved = None
        if self._moved is None:
            self._mark = litres
            self._moved = now - QUIET
        self._last = (now, litres)
        if not self._points or now - self._points[-1][0] >= EVERY:
            self._points.append((now, litres))
            while self._points[0][0] < now - DAY - EVERY:
                self._points.popleft()
        if litres - self._mark >= STEP * self._unit:
            if self._began is None:
                self._began = (now, self._mark)
            if self._since is None:
                self._since = now
            self._moved, self._mark = now, litres
        if self._began and now - self._moved > QUIET:
            if not known:
                self._refills.append((self._began[0], self._mark - self._began[1]))
            self._began = None
        if now - self._moved > BREAK or known:
            self._since = None
        while self._refills and self._refills[0][0] < now - LOOK_BACK:
            self._refills.popleft()
        before, self.found = self.found, {}
        if (rate := self._never_still(now)) is not None:
            self.found["never_still"] = rate
        if self._since is not None and now - self._since > RUNS:
            self.found["runs_long"] = self._rate(now - HOUR, now)
        if (rate := self._refilling(now)) is not None:
            self.found["refills"] = rate
        return before.keys() != self.found.keys()

    def _rate(self, start: float, end: float) -> float:
        inside = [p for p in self._points if start <= p[0] <= end] + [self._last]
        return max(0.0, inside[-1][1] - inside[0][1]) * HOUR / max(1.0, inside[-1][0] - inside[0][0])

    def _never_still(self, now: float) -> float | None:
        """The least that ran in any hour of the last day, when there was no hour without water."""
        pts = list(self._points)
        if now - pts[0][0] < DAY:
            return None
        least, hours, j = None, 0, 0
        for i, (t, v) in enumerate(pts):
            j = max(j, i)
            while j < len(pts) - 1 and pts[j][0] - t < HOUR:
                j += 1
            if pts[j][0] - t < HOUR:
                break
            if all(pts[k + 1][0] - pts[k][0] < GAP for k in range(i, j)):
                hours += 1
                rate = (pts[j][1] - v) * HOUR / (pts[j][0] - t)
                least = rate if least is None else min(least, rate)
        # most of the day must have been seen, or the quiet hour may have been missed
        return least if least is not None and hours * EVERY > DAY * 0.8 and least > MOVES * self._unit else None

    def _refilling(self, now: float) -> float | None:
        """The same small amount again and again, as when a toilet does not hold its water."""
        for _, size in reversed(self._refills):
            if not SIZE[0] <= size <= SIZE[1]:
                continue
            same = [(t, v) for t, v in self._refills if abs(v - size) <= ALIKE * size]
            if len(same) < TIMES:
                continue
            same = same[-TIMES:]
            apart = [b[0] - a[0] for a, b in zip(same, same[1:])]
            usual = median(apart)
            even = sum(usual / 1.7 <= x <= usual * 1.7 for x in apart)
            if APART[0] <= usual <= APART[1] and even >= TIMES - 2 and max(apart) < 2.5 * usual and now - same[-1][0] < 2.5 * usual:
                return median(v for _, v in same) * HOUR / usual
        return None

"""Adds up the pointer's turns. No Home Assistant code in here."""
from __future__ import annotations

from collections import deque

LONG_GAP = 3.0  # seconds without a picture after which the speed says nothing any more
STILL = 0.01  # turns, less than this is noise


class Counter:
    """Counts turns. Water only runs one way, so the count never goes down."""

    def __init__(self, turns: float = 0.0, raw: float | None = None, angle: float | None = None) -> None:
        self.turns = turns
        self._raw = turns if raw is None else raw
        self._angle = angle
        self._time: float | None = None
        self._track: deque[tuple[float, float]] = deque()

    def state(self) -> dict:
        return {"turns": self.turns, "raw": self._raw, "angle": self._angle}

    def _speed(self, now: float) -> float:
        """Degrees per second over the last two seconds."""
        old = [p for p in self._track if p[0] >= now - 2]
        if len(old) < 3 or old[-1][0] - old[0][0] < 0.3:
            return 0.0
        return max(0.0, (old[-1][1] - old[0][1]) * 360 / (old[-1][0] - old[0][0]))

    def add(self, now: float, angle: float) -> None:
        if self._angle is not None:
            step = (angle - self._angle + 180) % 360 - 180
            gap = None if self._time is None else now - self._time
            if gap is None or gap > LONG_GAP:
                # Water may have run unseen: whole turns are lost, but a pointer behind its old place has gone round.
                if step < -15:
                    step += 360
                self._track.clear()
            elif step < -90 or abs(self._speed(now) * gap - step - 360) < 60:
                step += 360
            self._raw += step / 360
        self._angle, self._time = angle, now
        self.turns = max(self.turns, self._raw)
        self._track.append((now, self._raw))
        while self._track and self._track[0][0] < now - 90:
            self._track.popleft()

    def moved(self, now: float, seconds: float) -> float:
        """Turns during the last so many seconds."""
        old = [p for p in self._track if p[0] >= now - seconds]
        return max(0.0, old[-1][1] - old[0][1]) if old else 0.0

    def flow(self, now: float) -> float:
        """Turns per minute right now."""
        old = [p for p in self._track if p[0] >= now - 10]
        if len(old) < 2 or old[-1][0] - old[0][0] < 2:
            return 0.0
        m = old[-1][1] - old[0][1]
        return 0.0 if m < STILL else m * 60 / (old[-1][0] - old[0][0])

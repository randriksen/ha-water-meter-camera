"""What the meter itself shows, and the water that ran while nobody was counting. No Home Assistant code in here."""
from __future__ import annotations

from math import floor

MOST_FLOW = 5000  # litres an hour, more than a house can take
SLACK = 20  # litres that the count may be behind


class Reading:
    def __init__(self, offset: float | None = None, loose: float = 0.0, missed: float = 0.0) -> None:
        self.offset = offset  # cubic metres on the meter when the count was zero
        self.loose = loose  # litres that can be lacking because the number was typed without decimals
        self.missed = missed  # the most litres that can have run while nobody was counting

    def data(self) -> dict:
        return {"offset": self.offset, "loose": self.loose, "missed": self.missed}

    def value(self, litres: float) -> float | None:
        return None if self.offset is None else self.offset + litres / 1000

    def typed(self, m3: float, litres: float, step: float = 0.0) -> None:
        """step: cubic metres for the last number that was typed."""
        self.offset, self.loose, self.missed = m3 - litres / 1000, step * 1000, 0.0

    @property
    def exact(self) -> bool:
        return self.offset is not None and self.loose + self.missed < 1

    def gap(self, seconds: float) -> None:
        self.missed += seconds / 3600 * MOST_FLOW

    def most(self, litres: float, step: float) -> float:
        """The most the meter can show now."""
        return self.value(litres) + (self.loose + self.missed + max(SLACK, 0.05 * step * 1000)) / 1000

    def _add(self, lacking: float) -> float:
        """Share what the count lacks between water that ran unseen, which is returned, and a number that was typed roughly."""
        ran = min(max(0.0, lacking - self.loose), self.missed)
        self.offset += (lacking - ran) / 1000  # the rest comes back through the count
        self.loose = max(0.0, self.loose - max(0.0, lacking - ran))
        return ran

    def shows(self, m3: float, step: float, litres: float) -> float:
        """The wheels show this now, and it can be up to one step more. Returns litres to add to the count."""
        lacking = (m3 - self.value(litres)) * 1000
        if lacking <= 0:
            return 0.0
        ran = self._add(lacking)
        self.missed = min(self.missed - ran, step * 1000)
        return ran

    def turned(self, m3: float, litres: float) -> float:
        """The meter stood at exactly this when the count was at litres. Returns litres to add to the count."""
        ran = self._add((m3 - self.value(litres)) * 1000)
        self.loose = self.missed = 0.0
        return ran


def number_typed(number: str, decimals: int, litres: float) -> tuple[float, float, float]:
    """What Reading.typed() needs, from the numbers on the wheels. A ? at the end is a wheel that can not be seen."""
    known = number.rstrip("?")
    step = 10.0 ** (len(number) - len(known) - decimals)
    return int(known) * step, litres, step


def last_place(m3: float) -> float:
    """The size of the last number when somebody types this."""
    return 1.0 if m3 == floor(m3) else 0.001

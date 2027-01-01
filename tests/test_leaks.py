"""Made-up days of water, with and without a leak."""
import random

import pytest

from custom_components.water_meter_camera.leaks import HOUR, Leaks


def day(uses=(), drip=0.0, hours=26.0, unit=1.0, known=(), off=()):
    """uses: (hour, litres, litres a minute). drip: litres an hour. known and off: (from, to) in hours. Returns what was found, as (hour, signs)."""
    leaks, litres, out, t = Leaks(unit), 0.0, [], 0
    while t < hours * HOUR:
        t += 5
        h = t / HOUR
        litres += drip * 5 / HOUR
        litres += sum(flow / 12 for start, size, flow in uses if start <= h < start + size / flow / 60)
        if any(a <= h < b for a, b in off):
            continue
        if leaks.add(t, litres, any(a <= h < b for a, b in known)):
            out.append((h, dict(leaks.found)))
    return out


def family(seed):
    """A busy day, still at night."""
    r = random.Random(seed)
    return [(r.uniform(6, 23), *r.choice([(0.6, 4), (1.2, 5), (1.5, 6), (2.5, 6), (4.5, 7), (6.0, 7), (60, 11)])) for _ in range(70)]


@pytest.mark.parametrize("seed", range(25))
def test_a_normal_day_is_no_leak(seed):
    assert day(family(seed)) == []


@pytest.mark.parametrize("rate", [0.5, 3.0, 20.0])
def test_water_that_never_stops(rate):
    found = day(family(1), drip=rate)
    assert found[0][1].keys() & {"never_still", "runs_long"}
    last = found[-1][1]
    assert last["never_still"] == pytest.approx(rate, rel=0.4)


def test_the_cameras_noise_is_no_leak():
    assert day(family(2), drip=0.03) == []


def test_a_toilet_that_keeps_refilling():
    refills = [(14.0 + i * 0.12, 0.9, 5) for i in range(14)]
    found = day([u for u in family(3) if u[0] < 13.5] + refills + [(14.65, 4.5, 7)], hours=20)
    assert list(found[0][1]) == ["refills"] and 14.7 < found[0][0] < 15.3
    assert found[0][1]["refills"] == pytest.approx(7.5, rel=0.2)
    assert found[-1][1] == {} and found[-1][0] < 16.5


def test_a_tap_left_open():
    found = day([(10, 1500, 8)])
    assert list(found[0][1]) == ["runs_long"] and 11.9 < found[0][0] < 12.2


def test_a_garden_valve_is_no_leak():
    assert day([(10, 1500, 8)], known=[(10, 13.5)]) == []


def test_time_that_was_not_seen_proves_nothing():
    assert day(drip=0.5, hours=30, off=[(2, 12)]) == []

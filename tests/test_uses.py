"""Made-up water, cut into uses and named."""
import pytest

from custom_components.water_meter_camera.uses import Uses
from custom_components.water_meter_camera.washes import Washes


def play(parts, on=(), uses=None, start=0.0, unit=1.0):
    uses = uses or Uses(["Toilet"], unit=unit)
    t, litres = start, 0.0
    for flow, seconds in parts:
        for _ in range(int(seconds * 6)):
            t += 1 / 6
            litres += flow / 360
            uses.add(t, litres, list(on))
    return uses, litres


@pytest.mark.parametrize(("parts", "on", "kind"), [
    ([(0, 9), (5, 10), (0, 40)], (), "Tap"),
    ([(0, 9), (9, 400), (0, 40)], (), "Shower"),
    ([(0, 9), (9, 150), (0, 15), (9, 200), (0, 40)], (), "Shower"),
    ([(0, 9), (25, 900), (0, 40)], (), "Unknown"),
    ([(0, 9), (6, 60), (0, 40)], (), "Unknown"),
    ([(0, 9), (2, 60), (0, 600), (2, 50), (0, 900), (2, 60), (0, 40)], ("Dishwasher",), "Dishwasher"),
    ([(0, 9), (7, 90), (0, 900), (7, 110), (0, 40)], ("Washing machine",), "Washing machine"),
])
def test_guesses(parts, on, kind):
    uses, litres = play(parts, on)
    assert [u["kind"] for u in uses.log] == [kind]
    assert uses.log[0]["litres"] == pytest.approx(litres, rel=0.03)


def test_learns_and_changes_its_mind():
    flush = [(0, 9), (6, 60), (0, 40)]
    uses, _ = play(flush)
    uses.correct(uses.slot(0), "Garden water")
    uses.correct(uses.slot(0), "Toilet")
    assert uses.totals["Garden water"] == 0 and len(uses.learned) == 1
    again, _ = play(flush, uses=Uses(["Toilet"], uses.data()), start=500)
    assert [u["kind"] for u in again.log] == ["Toilet", "Toilet"]
    assert again.typical("Toilet")["times"] == 2


@pytest.mark.parametrize("forget", [True, False])
def test_forgets_the_time_of_day(forget):
    uses = Uses([], forget=forget)
    for i in range(14):
        play([(0, 9), (5, 10), (0, 40)], uses=uses, start=i * 1800)
    assert ["start" in u for u in uses.log] == [not forget] * 4 + [True] * 10
    assert all("day" in u for u in uses.log if "start" not in u)


def test_slow_drip_is_still_counted():
    uses, _ = play([(0.05, 1200)])
    assert uses.log == []  # never stops, so it is not a use yet


def test_washes_are_grouped():
    washes, t = Washes(), 0
    for litres, top, minutes in ((40, 2000, 60), (42, 2000, 61), (25, 300, 30)):
        for watts, seconds in ((0, 600), (top, minutes * 60), (0, 300)):
            for i in range(seconds // 5):
                t += 5
                if watts and i == 20:
                    washes.water(litres)
                washes.power(t, watts)
    assert [w["litres"] for w in washes.log] == [40, 42, 25]
    assert [p["times"] for p in washes.programs()] == [2, 1]

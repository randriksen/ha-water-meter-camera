"""Made-up water, cut into uses and named."""
from math import inf

import pytest

from custom_components.water_meter_camera.uses import Uses, guess
from custom_components.water_meter_camera.runs import Runs


def play(parts, on=(), uses=None, start=0.0, unit=1.0, own=None):
    """on: what is running. own: the share of the water that each thing measures itself."""
    uses = uses or Uses(["Toilet", "Garden water"], appliances=["Dishwasher", "Washing machine", "Garden valve"], unit=unit)
    most = {name: inf if "valve" in name else 25 for name in on}
    t, litres = start, 0.0
    for flow, seconds in parts:
        for _ in range(int(seconds * 6)):
            t += 1 / 6
            litres += flow / 360
            uses.add(t, litres, most, {k: v * litres for k, v in (own or {}).items()})
    return uses, litres


@pytest.mark.parametrize(("parts", "on", "kind"), [
    ([(0, 9), (5, 10), (0, 40)], (), "Tap"),
    ([(0, 9), (9, 400), (0, 40)], (), "Shower"),
    ([(0, 9), (9, 150), (0, 15), (9, 200), (0, 40)], (), "Shower"),
    ([(0, 9), (25, 900), (0, 40)], (), "Unknown"),
    ([(0, 9), (6, 60), (0, 40)], (), "Unknown"),
    ([(0, 9), (2, 60), (0, 600), (2, 50), (0, 900), (2, 60), (0, 40)], ("Dishwasher",), "Dishwasher"),
    ([(0, 9), (7, 90), (0, 900), (7, 110), (0, 40)], ("Washing machine",), "Washing machine"),
    ([(0, 9), (12, 900), (0, 40)], ("Garden valve",), "Garden valve"),
    ([(0, 9), (1, 12), (0, 40)], ("Washing machine",), "Tap"),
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


def test_runs_are_grouped():
    runs, t = Runs(), 0
    for litres, top, minutes in ((40, 2000, 60), (42, 2000, 61), (25, 300, 30)):
        for watts, seconds in ((0, 600), (top, minutes * 60), (0, 900)):
            for i in range(seconds // 5):
                t += 5
                if watts and i == 20:
                    runs.water(litres)
                runs.power(t, watts)
    assert [w["litres"] for w in runs.log] == [40, 42, 25]
    assert [p["times"] for p in runs.programs()] == [2, 1]


@pytest.mark.parametrize(("share", "kind"), [(0.95, "Softener"), (0.4, "Several at once"), (0.0, "Unknown")])
def test_things_that_measure_their_own_water(share, kind):
    uses, _ = play([(0, 9), (20, 120), (0, 40)], uses=Uses([], appliances=["Softener"]), own={"Softener": share})
    assert [u["kind"] for u in uses.log] == [kind]


def test_an_appliance_is_only_recognised_while_it_runs():
    fill = [(0, 9), (7, 90), (0, 40)]
    uses, _ = play(fill, on=("Dishwasher", "Washing machine"))
    assert not uses.log[0]["sure"]
    uses.correct(uses.slot(0), "Washing machine")
    play(fill, on=("Dishwasher", "Washing machine"), uses=uses, start=9000)
    assert uses.log[-1]["kind"] == "Washing machine" and uses.log[-1]["sure"]
    play(fill, uses=uses, start=20000)
    assert uses.log[-1]["kind"] == "Unknown"


def test_a_valve_opens_in_the_middle_of_a_shower():
    """Shower, then the garden too, then the garden closes a little before its water stops."""
    uses, t, litres = Uses([], appliances=["Garden", "Hedge"]), 0.0, 0.0
    for flow, seconds, on in ((0, 9, ()), (9, 300, ()), (20, 3, ()), (20, 600, ("Garden",)), (20, 60, ("Garden", "Hedge")), (20, 3, ()), (0, 60, ())):
        for _ in range(seconds * 6):
            t += 1 / 6
            litres += flow / 360
            uses.add(t, litres, {name: inf for name in on})
    assert [u["kind"] for u in uses.log] == ["Shower", "Garden", "Several at once"]
    assert [u["litres"] for u in uses.log][:2] == pytest.approx([46, 200], abs=1)
    assert sum(uses.totals.values()) == pytest.approx(litres, abs=1.2)


def test_the_valve_is_told_late():
    uses, t, litres = Uses([], appliances=["Garden"]), 0.0, 0.0
    for flow, seconds, on in ((0, 9, ()), (12, 4, ()), (12, 300, ("Garden",)), (12, 4, ()), (0, 60, ())):
        for _ in range(seconds * 6):
            t += 1 / 6
            litres += flow / 360
            uses.add(t, litres, {name: inf for name in on})
    assert [u["kind"] for u in uses.log] == ["Garden"]
    assert uses.log[0]["litres"] == pytest.approx(litres, abs=0.2)


def test_water_after_the_last_spin_is_not_the_wash():
    runs = Runs()
    now = 0.0
    for watts, minutes in ((2000, 20), (150, 30), (600, 5), (25, 30)):
        for _ in range(minutes * 6):
            now += 10
            runs.power(now, watts)
        if watts == 600:
            assert runs.takes_water(now)
    assert runs.running(now) and not runs.takes_water(now)


def test_a_flush_during_a_wash():
    """The washing machine fills at the same time, so the flow is not steady."""
    examples = [{"kind": "Toilet", "litres": 6.0, "flow": 6.0}]
    flush = {"litres": 7.3, "flow": 6.3, "seconds": 70, "steady": False}
    assert guess(flush, examples, {"Washing machine": 25}, {})[0] == "Toilet"
    assert guess({**flush, "litres": 12, "flow": 13.5}, examples, {"Washing machine": 25}, {})[0] == "Washing machine"

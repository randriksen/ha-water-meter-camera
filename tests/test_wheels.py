"""Made-up number wheels: found, read, and used to catch up after time offline."""
from fake_meter import FakeMeter
import numpy as np
import pytest

from custom_components.water_meter_camera.reader import LearnError, open_picture
from custom_components.water_meter_camera.reading import Reading
from custom_components.water_meter_camera.wheels import Wheels, find


def grey(meter, turns):
    return np.asarray(open_picture(meter.jpeg(turns)), float)


def store(own):
    return {"own": {str(k): (v * 100).ravel().tolist() for k, v in own.items()}}


class Watch:
    """Counts and reads as the integration does."""

    def __init__(self, meter, step=1.0) -> None:
        self.meter = meter
        seen = len(meter.number) - meter.hide
        model, own = find([meter.jpeg(0) for _ in range(6)], meter.number[:seen] + "?" * meter.hide, meter.decimals)
        self.wheels, self.reading, self.turns, self.litres = Wheels(model, store(own)), Reading(), 0.0, 0.0
        self.reading.typed(meter.value(0), 0.0, step)

    def run(self, litres, looks):
        for _ in range(looks):
            self.turns += litres / looks / self.meter.per_turn
            self.litres += litres / looks
            self.wheels.look(grey(self.meter, self.turns), [0, 0])
            new = self.wheels.check(self.litres, self.reading.most(self.litres, self.wheels.step))
            if new:
                m3 = new[0] * self.wheels.step
                self.litres += self.reading.turned(m3, new[1]) if new[1] is not None else self.reading.shows(m3, self.wheels.step, self.litres)
            else:
                self.wheels.adjust(self.reading.value(self.litres) if self.reading.exact else None, self.litres)

    def offline(self, litres, hours):
        self.turns += litres / self.meter.per_turn
        self.reading.gap(hours * 3600)
        self.wheels.broken()

    @property
    def wrong(self):
        """Litres between what the meter shows and what we think it shows."""
        return (self.reading.value(self.litres) - self.meter.value(self.turns)) * 1000


@pytest.mark.parametrize("look", [{}, {"blur": 2.2, "grey": True}, {"glare": True, "light": 0.5}])
def test_finds_the_wheels(look):
    light = look.pop("light", 1.0)
    meter = FakeMeter(number="03851", **look)
    model, own = find([meter.jpeg(0, light=light) for _ in range(6)], "03851", 0)
    assert abs(model["angle"]) < 4 and sum(model["clear"]) >= 4
    assert model["first"] == pytest.approx([234, 150], abs=6)
    assert set(own) <= {0, 1, 3, 5, 8}


def test_another_number_is_not_found():
    meter = FakeMeter(number="03851")
    with pytest.raises(LearnError, match="no_wheels"):
        find([meter.jpeg(0) for _ in range(6)], "97264", 0)


@pytest.mark.parametrize("missed", [3400, 12600, 300])
def test_catches_up_after_time_offline(missed):
    """Whole cubic metres only. First it is at least right to the cubic metre, and right to the litre once a wheel has turned."""
    watch = Watch(FakeMeter(number="03851"), step=0.0)
    watch.run(200, 15)
    assert watch.litres == pytest.approx(200)
    watch.offline(missed, hours=48)
    watch.run(1, 10)
    assert -1000 <= watch.wrong <= 1
    assert watch.litres <= 201 + missed + 1
    left = 1000 - (201 + missed) % 1000
    watch.run(left - 20, 10)
    watch.run(40, 40)
    assert abs(watch.wrong) < 3
    assert watch.litres == pytest.approx(241 + missed + left - 20, abs=3)


def test_decimals_are_right_at_once():
    watch = Watch(FakeMeter(number="0385127", decimals=2), step=0.0)
    watch.offline(5300, hours=24)
    watch.run(1, 10)
    assert -12 < watch.wrong < 12
    assert watch.litres == pytest.approx(5301, abs=12)


def test_short_time_offline_can_not_add_much():
    """A misread after a minute offline must not add cubic metres."""
    watch = Watch(FakeMeter(number="03851"), step=0.0)
    watch.run(100, 8)
    watch.meter.number = "03856"
    watch.offline(0, hours=1 / 60)
    watch.run(1, 12)
    assert watch.litres == pytest.approx(101)


def test_a_rough_start_is_not_counted_as_water():
    """Somebody typed 3851 when the meter stood at 3851.6."""
    watch = Watch(FakeMeter(number="03851"), step=1.0)
    watch.turns = 600
    watch.run(390, 10)
    watch.run(20, 40)
    assert watch.litres == pytest.approx(410) and abs(watch.wrong) < 3


def test_dark_picture_changes_nothing():
    watch = Watch(FakeMeter(number="03851"), step=0.0)
    watch.offline(0, hours=48)
    for _ in range(10):
        watch.wheels.look(np.full((480, 640), 20.0), [0, 0])
        assert watch.wheels.check(0.0, watch.reading.most(0.0, 1.0)) is None


def test_hidden_decimals_are_used_when_the_glare_goes_away_and_left_when_it_comes_back():
    meter = FakeMeter(number="03851200", decimals=3, hide=3)
    watch = Watch(meter, step=0.0)
    watch.reading.typed(meter.value(0), 0.0)
    assert watch.wheels.clear[5:] == [False] * 3 and watch.wheels.step == 1
    watch.run(150, 30)
    assert watch.wheels.clear[5:] == [False] * 3
    meter.hide = 0
    watch.run(330, 110)
    assert watch.wheels.clear[5] and watch.wheels.step <= 0.1
    watch.offline(250, hours=3)
    watch.run(1, 10)
    assert -101 * watch.wheels.step * 10 <= watch.wrong <= 5
    assert watch.litres > 480 + 100
    meter.hide = 3
    watch.run(150, 480)  # to 3852.08
    assert watch.wheels.clear[5:] == [False] * 3 and watch.wheels.step == 1 and watch.wheels.shown == 3852


def test_hidden_decimals_are_not_used_when_the_count_is_rough():
    meter = FakeMeter(number="03851200", decimals=3)
    watch = Watch(meter, step=1.0)
    watch.wheels.clear[5:] = [False] * 3
    watch.wheels._measure()
    watch.wheels.shown = 3851
    watch.run(200, 60)
    assert watch.wheels.clear[5:] == [False] * 3


def test_a_wheel_that_turns_slowly_is_not_taken_for_glare():
    """On some meters the last wheel needs 200 litres to turn, and that can take all night."""
    watch = Watch(FakeMeter(number="03851", roll=200), step=1.0)
    watch.turns = 700
    watch.run(150, 20)
    watch.run(20, 400)
    assert watch.wheels.clear[4] and watch.wheels.shown == 3851
    watch.run(160, 60)
    assert watch.wheels.clear[4] and watch.wheels.shown == 3852
    assert -40 < watch.wrong < 40
    assert watch.litres == pytest.approx(330)

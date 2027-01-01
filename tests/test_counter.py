"""Counting with few pictures, lost pictures, noise and a restart."""
import random

import pytest

from custom_components.water_meter_camera.counter import Counter


@pytest.mark.parametrize("flow", [0.05, 0.5, 5, 15, 30, 42])
@pytest.mark.parametrize(("fps", "lost"), [(6, 0), (6, 0.3), (4, 0.1)])
def test_counts(flow, fps, lost):
    rnd, c, end = random.Random(1), Counter(), 2 if flow < 1 else 50
    t = turns = 0.0
    while t < 5 or turns < end:
        gap = rnd.uniform(0.8, 1.2) / fps
        t += gap
        if t > 5:
            turns = min(end, turns + flow * min(1, (t - 5) / 1.5) / 60 * gap)
        if rnd.random() >= lost:
            c.add(t, (turns * 360 + 77 + rnd.gauss(0, 0.5)) % 360)
    for _ in range(20):
        t += 0.2
        c.add(t, (turns * 360 + 77) % 360)
    assert c.turns == pytest.approx(end, abs=0.03)


def test_water_while_away():
    c = Counter()
    for i in range(50):
        c.add(i * 0.2, 99)
    back = Counter(**c.state())
    back.add(5000, 99 + 200)
    assert back.turns == pytest.approx(200 / 360, abs=0.001)


def test_noise_is_not_water():
    rnd, c = random.Random(1), Counter()
    for i in range(50000):
        c.add(i * 0.2, (10 + rnd.gauss(0, 2)) % 360)
    assert c.turns < 0.05 and c.flow(10000) == 0

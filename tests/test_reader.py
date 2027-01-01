"""The pointer is found and followed on made-up meters that look different from each other."""
import io

from PIL import Image, ImageChops
import pytest
from fake_meter import FakeMeter

from custom_components.water_meter_camera.counter import Counter
from custom_components.water_meter_camera.reader import LearnError, Reader, learn, learn_light, picture

METERS = {
    "red on white": {},
    "infrared, light pointer on a dark disc": {"grey": True, "disc": (25, 25, 25), "pointer": (210, 210, 210), "dial": (120, 120, 120)},
    "dark pointer": {"pointer": (30, 30, 30), "grey": True},
    "seen in a mirror": {"way": -1},
    "small in the picture": {"radius": 18, "center": (330, 260)},
    "large picture": {"size": (1280, 960), "center": (800, 620), "radius": 100},
    "low resolution": {"size": (320, 240), "center": (200, 150), "radius": 25},
    "blurred and noisy": {"blur": 2.5, "noise": 10},
    "with glare": {"glare": True},
}


@pytest.fixture(scope="module")
def learned():
    done = {}

    def get(name):
        if name not in done:
            meter = FakeMeter(**METERS[name])
            done[name] = (meter, *learn([j for _, _, j in meter.run(7, 40)]))
        return done[name]

    return get


@pytest.mark.parametrize("name", METERS)
def test_finds_the_fastest_pointer(learned, name):
    meter, model, how = learned(name)
    assert model["center"] == pytest.approx(meter.center, abs=max(2, meter.radius * 0.08))
    assert model["direction"] == meter.way
    assert how["score"] > 0.9
    assert picture(model, meter.jpeg(0.5)).startswith(b"\xff\xd8")


@pytest.mark.parametrize("name", METERS)
@pytest.mark.parametrize("flow", [0.5, 12, 40])
def test_counts_litres(learned, name, flow):
    meter, model, _ = learned(name)
    reader, counter = Reader(model), Counter()
    pictures = meter.run(flow, 20, start=3.7)
    for t, _, jpeg in pictures:
        angle, score = reader.read(jpeg)
        assert score > 0.85
        counter.add(t, angle)
    assert counter.turns == pytest.approx(pictures[-1][1] - pictures[0][1], abs=0.03)


def test_second_light_keeps_the_angle(learned):
    meter, model, _ = learned("red on white")
    dark = FakeMeter(grey=True, dial=(70, 70, 70), pointer=(190, 190, 190))
    assert Reader(model).read(dark.jpeg(0.5))[1] < 0.9
    both, _ = learn_light(model, [j for _, _, j in dark.run(7, 40)])
    assert len(model["looks"]) == 1 and len(both["looks"]) == 2
    reader = Reader(both)
    for turns in (0.1, 0.4, 0.8):
        (a, sa), (b, sb) = reader.read(meter.jpeg(turns)), reader.read(dark.jpeg(turns))
        assert min(sa, sb) > 0.9
        assert abs((a - b + 180) % 360 - 180) < 6


def _slipped(jpeg, x, y):
    out = io.BytesIO()
    ImageChops.offset(Image.open(io.BytesIO(jpeg)), x, y).save(out, "JPEG", quality=85)
    return out.getvalue()


@pytest.mark.parametrize("name", ["red on white", "infrared, light pointer on a dark disc", "small in the picture"])
def test_follows_a_slipping_camera(learned, name):
    meter, model, _ = learned(name)
    reader, counter, seen = Reader(model), Counter(), -9
    pictures = meter.run(9, 240, fps=4)
    far = round(meter.radius * 0.3)
    for i, (t, _, jpeg) in enumerate(pictures):
        part = min(1, i / len(pictures) * 1.2)
        angle, score = reader.read(_slipped(jpeg, round(far * part), round(-far * part)))
        assert score > 0.8
        counter.add(t, angle)
        if t - seen >= 1:
            seen = t
            reader.follow()
    assert reader.moved == pytest.approx([far, -far], abs=max(2, meter.radius * 0.08))
    assert counter.turns == pytest.approx(pictures[-1][1] - pictures[0][1], abs=0.05)


def test_stays_when_the_camera_does(learned):
    meter, model, _ = learned("red on white")
    reader = Reader(model)
    for flow in (0, 9):
        for _, _, jpeg in meter.run(flow, 120, fps=2):
            reader.read(jpeg)
            reader.follow()
    assert max(map(abs, reader.moved)) <= 2


def test_finds_the_pointer_after_a_knock(learned):
    meter, model, _ = learned("red on white")
    reader, jpeg = Reader(model), _slipped(meter.jpeg(0.3), 7, -5)
    for _ in range(5):
        reader.read(jpeg)
        reader.follow()
    assert reader.read(jpeg)[1] > 0.85


def test_says_what_is_wrong():
    meter = FakeMeter()
    with pytest.raises(LearnError, match="no_pictures"):
        learn([meter.jpeg(0)] * 5)
    with pytest.raises(LearnError, match="nothing_moves|too_slow|no_pointer"):
        learn([j for _, _, j in meter.run(0, 20)])
    with pytest.raises(LearnError, match="too_slow|no_pointer"):
        learn([j for _, _, j in meter.run(1, 40)])


def test_covered_camera_is_not_trusted(learned):
    _, model, _ = learned("red on white")
    hidden = FakeMeter(center=(200, 150), others=False, wheel=False)
    assert Reader(model).read(hidden.jpeg(0.2))[1] < 0.8
    assert Reader(model).read(b"not a picture") == (0.0, 0.0)
    assert Reader(model).read(FakeMeter(size=(320, 240)).jpeg(0))[1] == 0

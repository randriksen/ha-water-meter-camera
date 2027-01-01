"""Finds the turning pointer of a meter in camera pictures and reads its angle. No Home Assistant code in here."""
from __future__ import annotations

from collections.abc import Callable
import io

import numpy as np
from PIL import Image, ImageDraw

POINTS = 120  # how many directions the ring around the centre is read in
FINE = 8
CLEAR = 0.8  # below this the pointer is not seen clearly enough to be counted
FOLLOW = 0.003  # how much of a slow change in the light is taken in from each picture
NEAR = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)]
WIDE = [(x, y) for x in range(-6, 7, 2) for y in range(-6, 7, 2)]
LOOKS = 4  # how many kinds of light a meter can be learned in
GOOD = 0.9  # a pointer that fits worse than this is not trusted while learning
TURNS = 2  # turns the pointer must make while it is being learned
MAX_PICTURES = 300
MAX_SIDE = 4096
FORMATS = ("JPEG", "PNG", "WEBP")


class LearnError(Exception):
    """The pointer could not be learned. The text is a key in translations/en.json."""


def open_picture(data: bytes, mode: str = "L") -> Image.Image | None:
    """None for anything that is not a picture of a sensible size. What a camera sends can not be trusted."""
    try:
        with Image.open(io.BytesIO(data), formats=FORMATS) as im:
            short, long = sorted(im.size)
            return im.convert(mode) if short >= 32 and long <= min(MAX_SIDE, short * 4) else None
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        return None


def smaller(size: tuple[int, int], width: int) -> tuple[int, int]:
    """A size to work in. Tall pictures are made smaller too, because hundreds of them are kept in memory."""
    k = min(1.0, width / size[0], width * 1.5 / size[1])
    return max(1, round(size[0] * k)), max(1, round(size[1] * k))


class _Ring:
    """Reads the brightness in a ring around a centre, as one value for each direction."""

    def __init__(self, center, radii, shape) -> None:
        a = np.radians(np.arange(POINTS) * 360 / POINTS)
        x = center[0] + np.outer(radii, np.cos(a))
        y = center[1] + np.outer(radii, np.sin(a))
        h, w = shape
        self.inside = x.min() >= 0 and y.min() >= 0 and x.max() < w - 1 and y.max() < h - 1
        x, y = np.clip(x, 0, w - 1.001), np.clip(y, 0, h - 1.001)
        x0, y0 = x.astype(int), y.astype(int)
        fx, fy = x - x0, y - y0
        self._parts = [(y0, x0, (1 - fx) * (1 - fy)), (y0, x0 + 1, fx * (1 - fy)), (y0 + 1, x0, (1 - fx) * fy), (y0 + 1, x0 + 1, fx * fy)]

    def read(self, pictures: np.ndarray) -> np.ndarray:
        """Takes one picture or a stack of them."""
        return sum(pictures[..., y, x] * k for y, x, k in self._parts).mean(-2)


def _turned(rows: np.ndarray, degrees: np.ndarray) -> np.ndarray:
    """Turn each row by its own angle."""
    f = np.fft.rfft(rows, axis=-1)
    k = np.arange(f.shape[-1])
    return np.fft.irfft(f * np.exp(-1j * k * np.radians(degrees)[..., None]), POINTS, axis=-1)


def _match(rows: np.ndarray, pointer: np.ndarray, fine: int = FINE) -> tuple[np.ndarray, np.ndarray]:
    """Return (angle, score 0-1) for each row. The background must already be taken away."""
    q = rows - rows.mean(-1, keepdims=True)
    p = pointer - pointer.mean()
    c = np.fft.irfft(np.fft.rfft(q, axis=-1) * np.conj(np.fft.rfft(p)), POINTS * fine, axis=-1) * fine
    size = np.linalg.norm(q, axis=-1) * np.linalg.norm(p)
    best = c.argmax(-1)
    top = np.take_along_axis(c, best[..., None], -1)[..., 0]
    return best * 360 / (POINTS * fine), np.where(size > 1e-6, top / np.maximum(size, 1e-6), 0.0)


class Reader:
    """Turns one JPEG into the pointer's angle, by comparing the ring around its centre with how it was learned."""

    def __init__(self, model: dict, moved: list[float] | None = None) -> None:
        self._size = tuple(model["size"])
        self._center = model["center"]
        self._radii = np.arange(*model["radii"])
        self._way = model["direction"]
        self._first = [(np.array(k["background"], float), np.array(k["pointer"], float)) for k in model["looks"]]
        self._looks = [(background.copy(), pointer) for background, pointer in self._first]  # these follow the light
        self._pixel = max(1.0, float(self._radii[-1]) / 40)
        self._tries: dict[int, np.ndarray] = {}
        self._picture: np.ndarray | None = None
        self._last = (0.0, 0.0)
        self.moved = list(moved or [0.0, 0.0])  # how far the camera has slipped since it was learned
        self._ring = self._place(*self.moved)

    def _place(self, dx: float, dy: float) -> _Ring:
        return _Ring((self._center[0] + dx, self._center[1] + dy), self._radii, self._size[::-1])

    def read(self, jpeg: bytes) -> tuple[float, float]:
        """Return (angle in degrees, growing when water runs, and a score 0-1)."""
        im = open_picture(jpeg)
        if im is None or im.size != self._size:
            self._picture, self._last = None, (0.0, 0.0)
            return self._last
        self._picture = np.asarray(im)
        row = self._ring.read(self._picture)
        found = [_match(row - background, pointer) for background, pointer in self._looks]
        k = max(range(len(found)), key=lambda i: found[i][1])
        angle, score = found[k]
        if score >= CLEAR:
            background, pointer = self._looks[k]
            left = row - background - _turned(pointer[None], angle[None])[0]
            background += FOLLOW * (left - left.mean())  # sunlight, dust and a camera that warms up
        self._last = float(angle) * self._way % 360, float(score)
        return self._last

    @property
    def picture(self) -> np.ndarray | None:
        """The newest picture, in grey."""
        return self._picture

    def _fits(self, steps: list[tuple[int, int]]) -> np.ndarray:
        rows = [self._place(self.moved[0] + x * self._pixel, self.moved[1] + y * self._pixel).read(self._picture) for x, y in steps]
        return np.max([_match(np.array(rows) - background, pointer)[1] for background, pointer in self._first], 0)

    def follow(self) -> bool:
        """A camera can slip a little. Move along when that fits better. Call it about once a second. True when it moved."""
        if self._picture is None:
            return False
        angle, score = self._last
        if score < CLEAR:  # lost, so look a bit further away
            steps = WIDE
            fit = self._fits(steps)
            self._tries.clear()
            if fit.max() < CLEAR + 0.05:
                return False
        else:  # a pointer that stands still says little about the place, so wait until it has been most of the way round
            steps = NEAR
            self._tries[int(angle // 45)] = self._fits(steps)
            if len(self._tries) < 7:
                return False
            fit = np.mean(list(self._tries.values()), 0)
            self._tries.clear()
            if fit.max() - fit[0] < 0.002:
                return False
        x, y = steps[int(fit.argmax())]
        new = [self.moved[0] + x * self._pixel, self.moved[1] + y * self._pixel]
        if (x, y) == (0, 0) or np.hypot(*new) > self._radii[-1]:
            return False
        self.moved, self._ring = new, self._place(*new)
        return True


def _learn_look(rows: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Split ring readings into what stands still and what turns. Returns background, pointer, angles and scores."""
    background = np.median(rows, axis=0)
    left = rows - background
    left -= left.mean(-1, keepdims=True)
    pointer = left[np.linalg.norm(left, axis=-1).argmax()]
    for _ in range(8):
        angles, scores = _match(rows - background, pointer, 2)
        use = scores >= np.median(scores)
        pointer = _turned((rows - background)[use], -angles[use]).mean(0)
        background = (rows - _turned(np.broadcast_to(pointer, rows.shape), angles)).mean(0)
    # zero is the middle of the pointer, so that the angle stays the same when the light changes
    weight = np.abs(pointer - np.median(pointer)) ** 2
    middle = np.degrees(np.angle((weight * np.exp(1j * np.radians(np.arange(POINTS) * 360 / POINTS))).sum()))
    pointer = _turned(pointer[None], np.array([-middle]))[0]
    return background, pointer, *_match(rows - background, pointer)


def _lopsided(pointer: np.ndarray) -> bool:
    """A wheel with equal arms looks the same several times in a turn, and can not be followed."""
    p = pointer - pointer.mean()
    c = np.fft.irfft(np.abs(np.fft.rfft(p)) ** 2, POINTS)
    return c[POINTS // 8 : -POINTS // 8].max() < 0.6 * c[0]


def _steps(angles: np.ndarray) -> np.ndarray:
    return (np.diff(angles) + 180) % 360 - 180


def _wobble(angles: np.ndarray, steps: np.ndarray) -> float:
    """Degrees that the pointer seems to speed up and slow down in every turn, which it does when the centre is wrong."""
    if abs(steps.sum()) < 360 or len(steps) < 20:
        return 0.0
    way = np.concatenate([[0.0], np.cumsum(steps)])
    a, t = np.radians(angles), np.linspace(-1, 1, len(angles))
    terms = np.stack([np.ones_like(t), t, t**2, t**3, np.cos(a), np.sin(a)], 1)
    return float(np.hypot(*np.linalg.lstsq(terms, way, rcond=None)[0][4:]))


def _judge(rows: np.ndarray) -> dict:
    background, pointer, angles, scores = _learn_look(rows)
    clear = angles[scores >= 0.8]
    steps = _steps(clear)
    way = 1 if steps.sum() >= 0 else -1
    moving = steps[np.abs(steps) > 1]
    return {
        "background": background, "pointer": pointer, "score": float(np.median(scores)), "direction": way,
        "turns": abs(float(steps.sum())) / 360, "one_way": float((moving * way > 0).mean()) if len(moving) > len(steps) / 2 else 0.0,  # a clock in the picture only jumps now and then
        "step": float(np.median(np.abs(moving))) if len(moving) else 0.0, "lopsided": _lopsided(pointer),
        "contrast": float(np.ptp(pointer)), "wobble": _wobble(clear, steps),
    }


def _works(j: dict) -> bool:
    return j["score"] >= GOOD and j["one_way"] >= 0.85 and j["lopsided"] and j["turns"] >= TURNS and j["contrast"] >= 4


def _places(still: np.ndarray, count: int = 12) -> list[tuple[float, float, float]]:
    """Round areas where the picture changes, as (x, y, radius)."""
    h, w = still.shape
    pad = (h * 2, w * 2)
    yy, xx = np.mgrid[:h * 2, :w * 2]
    far = np.hypot(np.minimum(yy, h * 2 - yy), np.minimum(xx, w * 2 - xx))
    f = np.fft.rfft2(still, pad)
    found = []
    for r in np.geomspace(5, min(h, w) * 0.48, 22):
        disc, edge = far <= r, (far > r * 1.1) & (far <= r * 1.1 + max(2, r * 0.3))
        fit = np.fft.irfft2(f * np.fft.rfft2(disc / disc.sum() - edge / edge.sum()), pad)[:h, :w]
        for _ in range(4):
            y, x = np.unravel_index(fit.argmax(), fit.shape)
            if fit[y, x] <= 0:
                break
            found.append((float(fit[y, x]) * r**0.5, float(x), float(y), float(r)))
            fit[max(0, int(y - r)) : int(y + r) + 1, max(0, int(x - r)) : int(x + r) + 1] = -1
    out: list[tuple[float, float, float]] = []
    for _, x, y, r in sorted(found, reverse=True):
        if all(np.hypot(x - a, y - b) > 0.3 * min(r, c) or not 0.75 < r / c < 1.33 for a, b, c in out):
            out.append((x, y, r))
    return out[:count]


def _fit(pictures: np.ndarray, x: float, y: float, r: float, rough: bool) -> tuple[float, dict, tuple] | None:
    """Move the centre and the ring until the pointer fits best."""
    def look(cx, cy, a, b):
        ring = _Ring((cx, cy), np.linspace(a, b, 8), pictures.shape[1:])
        if not ring.inside:
            return None
        j = _judge(ring.read(pictures))
        # a strong pointer, an even turn and an even background all count. A ring that touches the rim goes wrong when the light shifts
        uneven = min(1.0, float(np.ptp(j["background"])) / max(1.0, j["contrast"]))
        return (j["score"] * min(1.0, 0.8 + j["contrast"] / 100) * (1.0 if j["lopsided"] else 0.5) * (0.5 + j["one_way"] / 2) * (1 - min(j["wobble"], 50) / 100) * (1 - uneven / 5), j)

    best, where = None, None
    for a, b in ((0.35, 0.6), (0.5, 0.9), (0.65, 0.95)):
        if (got := look(x, y, a * r, b * r)) and (best is None or got[0] > best[0]):
            best, where = got, (x, y, a * r, b * r)
    if best is None:
        return None
    step = r * 0.25
    while step >= (0.7 if rough else 0.4):
        better = True
        tries = 0
        while better and tries < 6:
            better, tries = False, tries + 1
            for d in ((1, 0, 0, 0), (-1, 0, 0, 0), (0, 1, 0, 0), (0, -1, 0, 0), (0, 0, 1, 1), (0, 0, -1, -1), (0, 0, 0, 1), (0, 0, 0, -1)):
                new = tuple(v + step * k for v, k in zip(where, d))
                if new[2] < 2 or new[3] - new[2] < 2 or new[3] > r * 1.3:
                    continue
                if (got := look(*new)) and got[0] > best[0] + 1e-4:
                    best, where, better = got, new, True
        step /= 2
    return best[0], best[1], where


def _stack(jpegs: list[bytes], width: int | None = None, box=None) -> tuple[np.ndarray, tuple[int, int]]:
    out, size = [], None
    for jpeg in jpegs:
        im = open_picture(jpeg)
        if im is None:
            continue
        if size is None:
            size = im.size
        if im.size != size:
            continue
        if box:
            im = im.crop(box)
        if width and (new := smaller(im.size, width)) != im.size:
            im = im.resize(new, Image.Resampling.BOX)
        out.append(np.asarray(im, np.uint8))
    if size is None:
        raise LearnError("no_pictures")
    return np.stack(out), size


def _spread(jpegs: list[bytes]) -> list[bytes]:
    if len(jpegs) < 40:
        raise LearnError("no_pictures")
    return jpegs[:MAX_PICTURES]


def learn(jpegs: list[bytes], progress: Callable[[float], None] = lambda _: None) -> tuple[dict, dict]:
    """Find the pointer in pictures taken while water runs. Returns the model and how well it went."""
    jpegs = _spread(jpegs)
    small, size = _stack(jpegs, 320)
    scale = size[0] / small.shape[2]
    light = small.astype(np.float32)
    light -= np.median(light, axis=(1, 2), keepdims=True)
    change = light.std(0)
    del light
    change = np.maximum(0, change - np.median(change) * 1.5)
    if change.max() < 2:
        raise LearnError("nothing_moves")
    places = _places(change)
    seen = []
    for i, (x, y, r) in enumerate(places):
        if got := _fit(small, x, y, r, rough=True):
            seen.append(got)
        progress((i + 1) / (len(places) + 2))
    fits = [s for s in seen if s[1]["score"] >= GOOD * 0.9 and s[1]["one_way"] >= 0.8 and s[1]["lopsided"] and s[1]["contrast"] >= 4]
    if not fits:
        raise LearnError("no_pointer")
    # many meters have slower pointers too. The fastest one counts
    most = max(s[1]["turns"] for s in fits)
    _, _, (x, y, a, b) = max((s for s in fits if s[1]["turns"] > most * 0.7), key=lambda s: s[0])
    x, y, a, b = ((x + 0.5) * scale - 0.5, (y + 0.5) * scale - 0.5, a * scale, b * scale)
    # once more in full detail, in the part of the picture that matters
    reach = b * 1.6 + 4
    box = (max(0, int(x - reach)), max(0, int(y - reach)), min(size[0], int(x + reach)), min(size[1], int(y + reach)))
    near, _ = _stack(jpegs, 200, box)
    zoom = (box[2] - box[0]) / near.shape[2]
    got = _fit(near, (x - box[0]) / zoom, (y - box[1]) / zoom, b / zoom / 0.9, rough=False)
    if got is None:
        raise LearnError("no_pointer")
    _, _, (x, y, a, b) = got
    x, y, a, b = x * zoom + box[0], y * zoom + box[1], a * zoom, b * zoom
    model = {"size": list(size), "center": [round(x, 1), round(y, 1)], "radii": [round(a, 1), round(b, 1), round(max(1.0, (b - a) / 12), 2)], "direction": 1, "looks": []}
    judged = _add(model, jpegs)
    progress(1.0)
    return model, judged


def _add(model: dict, jpegs: list[bytes]) -> dict:
    ring = _Ring(model["center"], np.arange(*model["radii"]), model["size"][::-1])
    rows = [ring.read(np.asarray(im, float)) for j in jpegs if (im := open_picture(j)) is not None and im.size == tuple(model["size"])]
    if len(rows) < 40:
        raise LearnError("no_pictures")
    j = _judge(np.array(rows))
    if j["step"] > 100 and j["score"] >= GOOD and j["one_way"] >= 0.85 and j["lopsided"]:
        raise LearnError("too_fast")
    if j["turns"] < TURNS:
        raise LearnError("too_slow" if j["turns"] > 0.1 else "nothing_moves")
    if not _works(j):
        raise LearnError("no_pointer")
    if model["looks"] and j["direction"] != model["direction"]:
        raise LearnError("no_pointer")
    model["direction"] = j["direction"]
    model["looks"] = [*model["looks"][-LOOKS + 1 :], {k: [round(float(v), 1) for v in j[k]] for k in ("background", "pointer")}]
    return {"score": j["score"], "turns": j["turns"]}


def learn_light(model: dict, jpegs: list[bytes]) -> tuple[dict, dict]:
    """Learn the same pointer in another light, such as with a lamp on."""
    model = {**model, "looks": list(model["looks"])}
    return model, _add(model, _spread(jpegs))


def picture(model: dict, jpeg: bytes) -> bytes:
    """The camera's picture with a ring around the pointer that was found."""
    if (im := open_picture(jpeg, "RGB")) is None:
        raise LearnError("no_pictures")
    angle = Reader(model).read(jpeg)[0] * model["direction"]
    (x, y), (_, r, _) = model["center"], model["radii"]
    r *= 1.25
    wide = max(2, im.width // 250)
    draw = ImageDraw.Draw(im)
    draw.ellipse((x - r, y - r, x + r, y + r), outline=(0, 230, 120), width=wide)
    c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    draw.line((x + r * c, y + r * s, x + r * 1.5 * c, y + r * 1.5 * s), fill=(0, 230, 120), width=wide * 2)
    if im.width > 800:
        im.thumbnail((800, 800))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()

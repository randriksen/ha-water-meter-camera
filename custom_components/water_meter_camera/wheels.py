"""Finds the number wheels when told what they show, and reads them later. No Home Assistant code in here."""
from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
import io
from math import floor

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .reader import LearnError, open_picture, smaller

TALL, BROAD = 24, 18  # the size a number is looked at in
GLARE = 250  # brighter than this says nothing
FOUND = 0.67  # how well the numbers must fit on average. Right ones gave 0.73 and more, wrong ones at most 0.65
CLOSE = 0.02  # a wheel fits what was typed when no other number fits this much better
SURE = 0.08  # how much better one number must fit than another before they are told apart
OWN = 0.8  # likeness of two pictures of the same number on the same meter is above this, and of other numbers below it
LOOKS = 5  # looks in a row before a number is believed
AGREE = 3  # different numbers a hidden wheel must show just when the count says so, before it is used
EXACT = 0.003  # cubic metres that the count can be wrong then
BLIND = 150  # looks in a row without sense, before a wheel is taken out of use
TURNING = 0.5  # of a step must run meanwhile too. A wheel can take a fifth of a step to turn, which is hours when little water runs


SHARE = 0.86  # of the height is the number itself
WIDTHS = (0.5, 0.62, 0.74)  # of a 0, as a part of its height
SOFT = (0.6, 1.8)  # cameras are often a bit out of focus so close to the meter


@lru_cache
def _drawn() -> np.ndarray:
    """The ten numbers, drawn in some widths and some blurs, as [kind, number, y, x]."""
    font = ImageFont.load_default(64)
    out = []
    for broad in WIDTHS:
        for soft in SOFT:
            row = []
            for n in "0123456789":
                im = Image.new("L", (120, 120), 0)
                ImageDraw.Draw(im).text((60, 60), n, fill=255, font=font, anchor="mm", stroke_width=1)
                im = im.crop(im.getbbox())
                im = im.resize((max(3, round(TALL * SHARE * broad * im.width / im.height / 0.68)), round(TALL * SHARE)), Image.Resampling.LANCZOS)
                cell = Image.new("L", (BROAD, TALL), 0)
                cell.paste(im, ((BROAD - im.width) // 2, (TALL - im.height) // 2))
                row.append(np.asarray(cell.filter(ImageFilter.GaussianBlur(soft)), float) / 255)
            out.append(row)
    return np.array(out)


@lru_cache
def _inside(kind: int) -> np.ndarray:
    """The part of a cell where the number is. The bright face of the meter can be just outside."""
    half = TALL * SHARE * WIDTHS[kind // len(SOFT)] / 2 + 1.2
    return np.broadcast_to(np.abs(np.arange(BROAD) - (BROAD - 1) / 2) <= half, (TALL, BROAD))


def _flat(cells: np.ndarray, free: np.ndarray) -> np.ndarray:
    """Take away the light that falls unevenly over each cell. Glare becomes 0."""
    v, u = np.mgrid[-1:1:TALL * 1j, -1:1:BROAD * 1j]
    base = np.stack([np.ones_like(u), u, v]).reshape(3, -1)
    c, m = cells.reshape(len(cells), -1), free.reshape(len(cells), -1).astype(float)
    normal = np.einsum("ik,nk,jk->nij", base, m, base) + np.eye(3) * 1e-3
    fit = np.linalg.solve(normal, ((c * m) @ base.T)[..., None])[..., 0]
    return (c - fit @ base) * m


def _ncc(cells: np.ndarray, free: np.ndarray, shapes: np.ndarray) -> np.ndarray:
    """Likeness of each cell with each shape, where the cell is free of glare. [cells, shapes]"""
    c, m, s = _flat(cells, free), free.reshape(len(cells), -1).astype(float), _flat(shapes, np.ones(shapes.shape))
    n = np.maximum(m.sum(1, keepdims=True), 1)
    c = (c - c.sum(1, keepdims=True) / n) * m
    size = np.sqrt((c**2).sum(1, keepdims=True) * np.maximum(m @ (s**2).T - (m @ s.T) ** 2 / n, 1e-9))
    return np.where(size > 1e-6, c @ s.T / np.maximum(size, 1e-6), 0)


def _sample(grey: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    h, w = grey.shape
    x, y = np.clip(x, 0, w - 1.001), np.clip(y, 0, h - 1.001)
    i, j = x.astype(int), y.astype(int)
    u, v = x - i, y - j
    return grey[j, i] * (1 - u) * (1 - v) + grey[j, i + 1] * u * (1 - v) + grey[j + 1, i] * (1 - u) * v + grey[j + 1, i + 1] * u * v


def _cells(grey: np.ndarray, place: dict, wheels: range, shifts: list[tuple[float, float]]) -> np.ndarray:
    """Cut the wheels out, upright and in one size. [wheel * shift, y, x]"""
    a, size = np.radians(place["angle"]), place["tall"] / (TALL * SHARE)
    along, down = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
    u, v = np.meshgrid((np.arange(BROAD) - (BROAD - 1) / 2) * size, (np.arange(TALL) - (TALL - 1) / 2) * size)
    out = []
    for i in wheels:
        for dx, dy in shifts:
            c = np.array(place["first"]) + along * (i * place["step"] + dx * size) + down * dy * size
            out.append(_sample(grey, c[0] + along[0] * u + down[0] * v, c[1] + along[1] * u + down[1] * v))
    return np.array(out)


SHIFTS = [(x, y) for x in (-2, -1, 0, 1, 2) for y in (-3, -2, -1, 0, 1, 2, 3)]


def _fit(grey: np.ndarray, place: dict, digits: list[int], kind: int) -> float:
    cells = _cells(grey, place, range(len(digits)), [(0, 0)]) * place["sign"]
    like = _ncc(cells, (np.abs(cells) < GLARE) & _inside(kind), _drawn()[kind][digits])
    return float(np.clip(np.diagonal(like), -0.2, None).mean())


def _rough(grey: np.ndarray, digits: list[int], progress: Callable[[float], None]) -> list[tuple[float, dict]]:
    """Look for the row of numbers in every direction and size."""
    new = smaller(grey.shape[::-1], 320)
    zoom = grey.shape[1] / new[0]
    small = Image.fromarray(grey.clip(0, GLARE).astype(np.uint8)).resize(new, Image.Resampling.BOX)
    side = int(np.hypot(*small.size)) + 2
    board = Image.new("L", (side, side), int(np.median(np.asarray(small))))
    board.paste(small, ((side - small.width) // 2, (side - small.height) // 2))
    pad = 480 if side + 48 <= 480 else side + 48
    kind = 2 * (len(WIDTHS) // 2) + 1
    inside = _inside(kind)[0]
    shapes = _drawn()[kind][:, :, inside]
    found, angles = [], range(-180, 180, 6)
    for k, angle in enumerate(angles):
        im = np.asarray(board.rotate(angle, Image.Resampling.BILINEAR, fillcolor=board.getpixel((0, 0))), float)
        im -= im.mean()
        f, f2 = np.fft.rfft2(im, (pad, pad)), np.fft.rfft2(im**2, (pad, pad))
        for tall in (10, 12.5, 15.5, 19.5, 24, 30, 38):
            th, tw = round(tall / SHARE), round(tall / SHARE * inside.sum() / TALL)
            if tall * len(digits) * 0.7 > side:
                continue
            box = np.fft.rfft2(np.ones((th, tw)), (pad, pad)).conj()
            mean, square = np.fft.irfft2(f * box, (pad, pad)), np.fft.irfft2(f2 * box, (pad, pad))
            size = np.sqrt(np.maximum(square - mean**2 / (th * tw), th * tw * 9.0))
            maps = {}
            for d in set(digits):
                t = np.asarray(Image.fromarray(shapes[d]).resize((tw, th), Image.Resampling.BILINEAR), float)
                t = t - t.mean()
                maps[d] = np.fft.irfft2(f * np.fft.rfft2(t / np.linalg.norm(t), (pad, pad)).conj(), (pad, pad))[:side, :side] / size[:side, :side]
            for sign in (1, -1):
                for step in np.arange(0.85, 2.3, 0.15) * tall:
                    far = round(step * (len(digits) - 1))
                    if far + tw >= side:
                        break
                    total = sum(np.maximum(sign * maps[d][:, round(i * step) : side - far + round(i * step)], -0.2) for i, d in enumerate(digits)) / len(digits)
                    y, x = np.unravel_index(total.argmax(), total.shape)
                    a = np.radians(angle)
                    px, py = x + (tw - 1) / 2 - side / 2, y + (th - 1) / 2 - side / 2
                    cx, cy = px * np.cos(a) - py * np.sin(a) + small.width / 2, px * np.sin(a) + py * np.cos(a) + small.height / 2
                    found.append((float(total[y, x]), {"first": [cx * zoom, cy * zoom], "angle": float(angle), "step": step * zoom, "tall": tall * zoom, "sign": sign}))
        progress((k + 1) / len(angles))
    return sorted(found, key=lambda t: -t[0])


def _fine(grey: np.ndarray, place: dict, digits: list[int]) -> tuple[float, dict]:
    best = (-1.0, place, 0)
    for kind in range(len(_drawn())):
        here, score = place, _fit(grey, place, digits, kind)
        for size in (1.0, 0.5, 0.25, 0.12):
            better = True
            while better:
                better = False
                t, a = here["tall"], np.radians(here["angle"])
                for dx, dy, da, ds, dt in ((1, 0, 0, 0, 0), (-1, 0, 0, 0, 0), (0, 1, 0, 0, 0), (0, -1, 0, 0, 0), (0, 0, 4, 0, 0), (0, 0, -4, 0, 0),
                                           (0, 0, 0, 1, 0), (0, 0, 0, -1, 0), (-2, 0, 0, 1, 0), (2, 0, 0, -1, 0), (0, 0, 0, 0, 1), (0, 0, 0, 0, -1)):
                    x, y = dx * size * t * 0.12, dy * size * t * 0.12
                    new = {**here, "first": [here["first"][0] + x * np.cos(a) - y * np.sin(a), here["first"][1] + x * np.sin(a) + y * np.cos(a)],
                           "angle": here["angle"] + da * size, "step": here["step"] + ds * size * t * 0.06, "tall": t * (1 + dt * size * 0.12)}
                    if (s := _fit(grey, new, digits, kind)) > score + 1e-4:
                        here, score, better = new, s, True
                        break
        if score > best[0]:
            best = (score, here, kind)
    return best[0], {**best[1], "kind": best[2]}


def _likes(grey: np.ndarray, place: dict, count: int, shapes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How well each shape fits each wheel, and the wheels as they look where the best one fits. [wheel, shape], [wheel, shape, y, x]"""
    cells = _cells(grey, place, range(count), SHIFTS) * place["sign"]
    like = _ncc(cells, (np.abs(cells) < GLARE) & _inside(place["kind"]), shapes).reshape(count, len(SHIFTS), -1)
    at = like.argmax(1)
    return like.max(1), cells.reshape(count, len(SHIFTS), TALL, BROAD)[np.arange(count)[:, None], at]


def _patch(cell: np.ndarray) -> np.ndarray:
    c = _flat(cell[None], np.ones((1, TALL, BROAD)))[0].reshape(TALL, BROAD)
    return c / (np.abs(c).max() or 1)


def _points(drawn: np.ndarray, own: dict[int, np.ndarray], own_like: np.ndarray) -> np.ndarray:
    """One scale for numbers that have been seen on this meter and numbers that have only been drawn. [wheel, number]"""
    out = np.clip(drawn - 0.7, -0.4, 0.15)
    for k, d in enumerate(own):
        out[:, d] = np.clip((own_like[:, k] - OWN) * 3, -0.4, 0.5)
    return out


def find(jpegs: list[bytes], number: str, decimals: int, progress: Callable[[float], None] = lambda _: None) -> tuple[dict, dict[int, np.ndarray]]:
    """Find the wheels that show this number. It can end with a ? for each wheel that can not be seen now. Returns where they are, and how the numbers look on this meter."""
    pictures = [np.asarray(im) for j in jpegs[-9:] if (im := open_picture(j)) is not None]
    pictures = [p for p in pictures if p.shape == pictures[-1].shape]
    if not pictures:
        raise LearnError("no_pictures")
    grey, digits = np.median(pictures, 0).astype(np.float32), [int(c) for c in number.rstrip("?")]
    best = None
    for _, place in _rough(grey, digits, progress)[:16]:
        score, place = _fine(grey, place, digits)
        like, cells = _likes(grey, place, len(digits), _drawn()[place["kind"]])
        right = like[np.arange(len(digits)), digits]
        fits = (right > 0.55) & (right >= like.max(1) - CLOSE)
        if best is None or (fits.sum(), score) > best[0]:
            best = (fits.sum(), score), place, fits, like, cells
    (count, score), place, fits, like, cells = best
    if count < max(2, 0.7 * len(digits)) or score < FOUND:
        raise LearnError("no_wheels")
    own: dict[int, np.ndarray] = {}
    for i in np.argsort(-like[np.arange(len(digits)), digits]):
        if fits[i]:
            own.setdefault(digits[i], _patch(cells[i, digits[i]]))
    points = _points(like, own, _likes(grey, place, len(digits), np.array(list(own.values())))[0])
    right = points[np.arange(len(digits)), digits]
    points[np.arange(len(digits)), digits] = -1
    clear = fits | (right > points.max(1) + SURE)
    model = {k: round(float(place[k]), 2) for k in ("angle", "step", "tall")} | {
        "first": [round(float(v), 1) for v in place["first"]], "sign": int(place["sign"]), "kind": int(place["kind"]),
        "number": number, "decimals": decimals, "clear": [bool(c) for c in clear] + [False] * (len(number) - len(digits))}
    return model, own


def outline(model: dict, jpeg: bytes) -> bytes:
    """The camera's picture with a frame around each wheel, green when it can be read."""
    if (im := open_picture(jpeg, "RGB")) is None:
        raise LearnError("no_pictures")
    draw, a = ImageDraw.Draw(im), np.radians(model["angle"])
    along, down = np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])
    for i, clear in enumerate(model["clear"]):
        c = np.array(model["first"]) + along * i * model["step"]
        x, y = along * model["tall"] * 0.42, down * model["tall"] * 0.6
        draw.line([tuple(c + p) for p in (-x - y, x - y, x + y, y - x, -x - y)], fill=(0, 230, 120) if clear else (240, 90, 60), width=max(2, im.width // 250))
    if im.width > 800:
        im.thumbnail((800, 800))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


class Wheels:
    """Reads the wheels again and again, and tells when they show something new."""

    def __init__(self, model: dict, data: dict | None = None) -> None:
        data = data or {}
        self._model, self._count = model, len(model["clear"])
        self.clear: list[bool] = list(data.get("clear", model["clear"]))  # changes when the light does
        self._measure()
        self.shown: int = data.get("shown", int(model["number"][: self._last + 1]))
        self._agreed: dict[int, set[int]] = {}
        self._blind, self._blind_from = 0, 0.0  # looks without sense, and the count when they began
        self._certain: bool = data.get("certain", True)
        self._own = {int(k): np.array(v, float).reshape(TALL, BROAD) / 100 for k, v in data.get("own", {}).items()}
        self._points: np.ndarray | None = None
        self._own_like: np.ndarray | None = None
        self._cells: np.ndarray | None = None
        self._drawn_cells: np.ndarray | None = None
        self._same: float | None = None  # litres when the old number was last seen
        self._new: tuple[int, float, bool] | None = None
        self._times = 0

    def data(self) -> dict:
        return {"clear": self.clear, "shown": self.shown, "certain": self._certain, "own": {str(k): (v * 100).round().astype(int).ravel().tolist() for k, v in self._own.items()}}

    def _measure(self) -> None:
        self._last = max(i for i, c in enumerate(self.clear) if c)  # the finest wheel that can be read
        self.step = 10.0 ** (self._count - 1 - self._last - self._model["decimals"])  # cubic metres for each number on it

    def typed(self, m3: float) -> None:
        self.shown, self._certain = floor(m3 / self.step + 1e-6), False
        self.broken()

    def broken(self) -> None:
        """Water can have run unseen, so the next new number says nothing about when the wheel turned."""
        self._same = self._new = None
        self._times = 0

    def look(self, grey: np.ndarray, moved: list[float]) -> None:
        place = {**self._model, "first": [c + m for c, m in zip(self._model["first"], moved)]}
        drawn, self._drawn_cells = _likes(grey, place, self._count, _drawn()[place["kind"]])
        self._own_like = np.zeros((self._count, 10))
        keys = list(self._own)
        like = np.zeros((self._count, 0))
        if keys:
            like, self._cells = _likes(grey, place, self._count, np.array([self._own[k] for k in keys]))
            self._own_like[:, keys] = like
        self._points = _points(drawn, self._own, like)

    def _digits(self, n: np.ndarray) -> np.ndarray:
        return np.asarray(n)[..., None] // 10 ** np.arange(self._last, -1, -1) % 10

    def _read(self, highest: int) -> tuple[int, bool] | None:
        """(number, sure of it), from what the wheels can show now."""
        clear = [i for i in range(self._last + 1) if self.clear[i]]
        can = np.arange(self.shown, min(max(highest, self.shown), self.shown + 20000) + 1)
        digits = self._digits(can)[:, clear]
        total = self._points[clear, digits].sum(1)
        top = total.max()
        if total[0] > top - SURE:
            return (self.shown, True) if self._points[clear, digits[0]].min() > -0.25 else None
        near = np.flatnonzero(total > top - SURE)
        k = near[0]  # the least it can be
        same = digits[k] == digits[0]
        if self._points[clear, digits[k]].min() < -0.2 or any(self._own_like[c, d] < OWN for c, d, s in zip(clear, digits[k], same) if s and d in self._own):
            return None  # a wheel on its way round, or other light on all of them
        return int(can[k]), len(near) == 1

    def check(self, litres: float, most: float) -> tuple[int, float | None] | None:
        """Call after look(), with the count and the most cubic metres the meter can show. Returns the new number, and the count when the wheel turned if that was seen."""
        seen = self._read(floor(most / self.step + 1e-9))
        if seen is None:
            if not self._blind:
                self._blind_from = litres
            self._blind += 1
            return None
        self._blind = 0
        number, sure = seen
        if number == self.shown:
            self._new, self._same = None, litres
            self._times += 1
            if self._times >= LOOKS:
                self._teach()
            return None
        if self._new is None or self._new[0] != number:
            self._new, self._times = (number, litres, sure), 0
        self._times += 1
        if self._times < LOOKS:
            return None
        turned = None
        first = self._new[1]
        if self._same is not None and number == self.shown + 1 and first - self._same < max(0.05 * self.step * 1000, 0.5):
            turned = first  # a wheel is all the way round just when the meter stands at a whole number
        self._certain = sure and (self._certain or turned is None)
        self.shown, self._same, self._new, self._times = number, litres, None, 0
        return number, turned

    def _teach(self) -> None:
        """Remember how the numbers look here. Much better than drawn ones."""
        for i, d in enumerate(self._digits(self.shown)):
            d = int(d)
            if not self.clear[i]:
                continue
            if d in self._own:
                if self._own_like[i, d] > OWN + 0.05:
                    self._own[d] = 0.98 * self._own[d] + 0.02 * _patch(self._cells[i, list(self._own).index(d)])
            elif self._certain:
                self._own[d] = _patch(self._drawn_cells[i, d])
                return  # the other lists belong to the old set

    def adjust(self, m3: float | None, litres: float) -> bool:
        """Start to use wheels that have become visible, and stop using those that have been hidden. m3: what the meter shows, only when that is known to the litre. Call after check()."""
        if self._blind >= BLIND and litres - self._blind_from >= TURNING * self.step * 1000:
            self._blind = 0
            best = self._points.max(1)
            worst = min((i for i, c in enumerate(self.clear) if c), key=lambda i: best[i])
            if sum(self.clear) < 2 or best[worst] > 0.05:
                return False
            old = self._last
            self.clear[worst] = False
            self._measure()
            self.shown //= 10 ** (old - self._last)
            self.broken()
            return True
        if m3 is None:
            return False
        for i in (i for i, c in enumerate(self.clear) if not c):
            unit = 10.0 ** (self._count - 1 - i - self._model["decimals"])
            low, high = floor((m3 - EXACT) / unit), floor((m3 + EXACT) / unit)
            if low != high:
                continue  # it may be turning now, and a wheel for single litres always is
            expected, others = low % 10, np.delete(self._points[i], low % 10).max()
            agreed = self._agreed.setdefault(i, set())
            if self._points[i, expected] > max(others + SURE, -0.15):
                agreed.add(expected)
            elif others > self._points[i, expected] + SURE:
                agreed.clear()
            if len(agreed) >= AGREE:
                self.clear[i], self._agreed = True, {}
                self._measure()
                self.shown = floor(m3 / self.step + 1e-6)
                self.broken()
                return True
        return False

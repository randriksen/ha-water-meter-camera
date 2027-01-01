"""Draws a made-up water meter. Nothing in here comes from a real one."""
from __future__ import annotations

import io
import math
import random

from PIL import Image, ImageDraw, ImageFilter


class FakeMeter:
    def __init__(self, size=(640, 480), center=(400, 300), radius=50, dial=(235, 235, 230), disc=None, pointer=(200, 20, 20), others=True,
                 wheel=True, clock=True, noise=3.0, blur=0.8, way=1, grey=False, glare=False, quality=75, seed=1) -> None:
        self.__dict__.update(locals())
        self._rnd = random.Random(seed)
        self._noise = [Image.effect_noise(size, max(noise, 0.01) * 2) for _ in range(6)]

    def _hand(self, d, x, y, r, angle, colour) -> None:
        a = math.radians(angle)
        at = lambda k, t: (x + r * k * math.cos(a + t), y + r * k * math.sin(a + t))
        d.polygon([at(0.92, 0), at(0.35, 0.5), at(0.25, math.pi), at(0.35, -0.5)], fill=colour)

    def jpeg(self, turns: float, seconds: float = 0.0, light: float = 1.0) -> bytes:
        big = 2
        w, h = self.size
        im = Image.new("RGB", (w * big, h * big), (40, 42, 45))
        d = ImageDraw.Draw(im)
        (x, y), r = (v * big for v in self.center), self.radius * big
        s = self.radius / 50 * big
        mx, my = x - 90 * s, y - 70 * s  # the middle of the whole meter
        d.ellipse((mx - 190 * s, my - 190 * s, mx + 190 * s, my + 190 * s), fill=self.dial, outline=(90, 90, 90), width=int(6 * s))
        for i in range(5):
            d.rectangle((mx - 90 * s + i * 36 * s, my - 90 * s, mx - 60 * s + i * 36 * s, my - 50 * s), fill=(20, 20, 20))
            d.text((mx - 80 * s + i * 36 * s, my - 78 * s), str((i * 3 + 1) % 10), fill=(240, 240, 240))
        spots = [(x, y, 1.0)]
        if self.others:
            spots += [(mx, my + 125 * s, 0.1), (mx - 90 * s, my + 70 * s, 0.01)]
        for px, py, speed in spots:
            if self.disc:
                d.ellipse((px - r, py - r, px + r, py + r), fill=self.disc)
            for i in range(10):
                a = math.radians(i * 36)
                d.line((px + r * math.cos(a), py + r * math.sin(a), px + r * 1.1 * math.cos(a), py + r * 1.1 * math.sin(a)), fill=(60, 60, 60), width=int(2 * s))
            self._hand(d, px, py, r, self.way * 360 * turns * speed + 40, self.pointer)
        if self.wheel:
            a0 = -self.way * turns * 360 * 4.3
            for i in range(6):
                self._hand(d, mx, my + 10 * s, 24 * s, a0 + i * 60, (30, 30, 30))
        if self.glare:
            d.ellipse((x - 10 * s, y - 60 * s, x + 40 * s, y - 20 * s), fill=(250, 250, 250))
        im = im.resize(self.size, Image.Resampling.BOX).filter(ImageFilter.GaussianBlur(self.blur))
        if self.clock:
            ImageDraw.Draw(im).text((10, 10), f"2000-01-01 00:{int(seconds) // 60 % 60:02d}:{int(seconds) % 60:02d}", fill=(255, 255, 255))
        if self.grey:
            im = im.convert("L")
        im = im.point(lambda v: v * light)
        if self.noise:
            n = self._rnd.choice(self._noise).convert(im.mode)
            im = Image.blend(im, n, 0.0) if not self.noise else Image.merge(im.mode, [_add(b, n.getchannel(0)) for b in im.split()])
        out = io.BytesIO()
        im.save(out, "JPEG", quality=self.quality)
        return out.getvalue()

    def run(self, litres_a_minute: float, seconds: float, fps: float = 6, per_turn: float = 1.0, start: float = 0.3) -> list[tuple[float, float, bytes]]:
        """(time, turns, jpeg) while water runs."""
        out, t = [], 0.0
        while t < seconds:
            turns = start + litres_a_minute / per_turn / 60 * t
            out.append((t, turns, self.jpeg(turns, t)))
            t += self._rnd.uniform(0.7, 1.3) / fps
        return out


def _add(band, noise):
    from PIL import ImageChops

    return ImageChops.add(band, noise, 1, -128)

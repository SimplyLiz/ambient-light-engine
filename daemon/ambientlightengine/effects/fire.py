"""Fireplace as a field: ember bed at the bottom, flame tongues grow up and die, slow wind.

Tested on the H6076 with 7 segments at 20 fps. Depends only on height y; x is ignored (for now).
Deliberately without white or blue. Uses Python's random.Random(seed): deterministic per seed in
Python, but not part of the language-neutral conformance vectors (only heat_rgb is).
"""
import math
import random
from typing import Sequence

from ..engine.field import RGB, Effect, Point

PALETTE = [(0.0, (6, 1, 0)), (0.25, (90, 8, 0)), (0.5, (200, 40, 0)),
           (0.75, (255, 95, 5)), (1.0, (255, 165, 30))]   # heat -> RGB 0..255


def heat_rgb(h: float) -> RGB:
    h = max(0.0, min(1.0, h))
    for (a, ca), (b, cb) in zip(PALETTE, PALETTE[1:]):
        if h <= b:
            t = (h - a) / (b - a)
            return tuple((ca[j] + (cb[j] - ca[j]) * t) / 255 for j in range(3))
    return tuple(c / 255 for c in PALETTE[-1][1])


class Fire(Effect):
    def __init__(self, seed=None, rate: float = 2.2):
        self.r = random.Random(seed)
        self.rate = rate                     # new flames per second (mean)
        self.t = 0.0
        self.ph = [self.r.uniform(0, 6.3) for _ in range(4)]
        self.flames: list[dict] = []
        self.wind, self.ember = 0.8, 0.32

    def advance(self, dt: float) -> None:
        r, p = self.r, self.ph
        for f in self.flames:
            f["age"] += dt
        self.flames = [f for f in self.flames if f["age"] < f["life"]]
        self.t = t = self.t + dt
        self.wind = 0.8 + 0.12 * math.sin(t * 0.7 + p[0]) + 0.08 * math.sin(t * 1.9 + p[1])
        self.ember = 0.32 + 0.08 * math.sin(t * 1.3 + p[2]) + 0.05 * math.sin(t * 3.1 + p[3])
        if r.random() < dt * self.rate or not self.flames:
            self.flames.append({"age": 0.0, "life": r.uniform(1.5, 3.8),
                                "h": r.uniform(0.5, 1.15), "e": r.uniform(0.5, 1.0)})

    def heat(self, y: float) -> float:
        s = self.ember * max(0.0, 1 - y * 2.2)                       # ember bed
        for f in self.flames:
            a = f["age"] / f["life"]
            env = math.sin(math.pi * a)                              # soft on and off
            top = f["h"] * self.wind * (0.35 + 0.65 * a)             # tongue grows
            if y < top:
                s += 0.4 * f["e"] * env * (1 - y / top) ** 0.7
            lick = a * f["h"] * 1.2                                  # wandering core
            s += 0.3 * f["e"] * env * math.exp(-((y - lick) / 0.12) ** 2)
        return 1 - math.exp(-1.6 * s)                                # soft saturation

    def sample(self, points: Sequence[Point]) -> list[RGB]:
        return [heat_rgb(self.heat(y)) for _, y in points]

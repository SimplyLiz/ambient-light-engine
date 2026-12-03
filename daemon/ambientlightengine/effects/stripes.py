"""Fixed colour stripes over the height (e.g. Pride) as a static field.

Point sampling, no blending at the borders: a flag stays a flag. With 6 stripes on 7 segments one
stripe gets two segments (for Pride: yellow).
"""
from typing import Sequence

from ..engine.field import RGB, Effect, Point

PRIDE = [(115, 41, 130), (36, 64, 142), (0, 128, 38), (255, 237, 0), (255, 140, 0), (228, 3, 3)]  # bottom -> top


class Stripes(Effect):
    def __init__(self, colors: Sequence[Sequence[int]]):
        """colors: RGB 0..255, bottom -> top."""
        self.colors = [tuple(c / 255 for c in col) for col in colors]

    def advance(self, dt: float) -> None:
        pass

    def sample(self, points: Sequence[Point]) -> list[RGB]:
        n = len(self.colors)
        return [self.colors[max(0, min(n - 1, int(y * n)))] for _, y in points]

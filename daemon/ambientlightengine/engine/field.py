"""The virtual light field: effects are functions over place and time.

Coordinates: x = position in the room (free unit; -1 = left of the screen, +1 = right, 0 = no side),
y = height on the lamp, 0 bottom ... 1 top.
"""
from typing import Sequence

Point = tuple[float, float]      # (x, y)
RGB = tuple[float, float, float]  # 0..1, sRGB-coded drive values (sent to the lamp as is, gamma 1)


class Effect:
    """An effect advances in time and can be sampled at arbitrary points.

    advance() is called exactly once per frame, sample() any number of times afterwards (a lamp with
    7 segments and one with 84 see the same simulation). No smoothing, no brightness, no hardware:
    that is the mapper's job (engine.mapper.Device).
    """

    def advance(self, dt: float) -> None:
        raise NotImplementedError

    def sample(self, points: Sequence[Point]) -> list[RGB]:
        raise NotImplementedError


def column(n: int, x: float = 0.0) -> list[Point]:
    """Sample points of a vertical lamp with n segments: segment centres, bottom -> top."""
    return [(x, (i + 0.5) / n) for i in range(n)]

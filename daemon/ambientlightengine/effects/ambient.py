"""Ambilight as an effect: the edge colours of an ALP sender on vertical lamps.

Coordinates: x < 0 is the left picture edge, x > 0 the right one, x = 0 (lamp without side) the mean
of both. y runs like l/r in ALP from bottom to top; a lamp with 7 segments samples the edge at its
segment centres (linear between fields, any field count).

Per frame (advance) the shown state of every field moves towards the latest frame by at most SLEW
per second and channel: this interpolates the sender's ~10 Hz to the engine clock and is the flash
guard for video content: a full change takes at least 1/SLEW s, so at most 2 large changes per
second, whatever the video does. SLEW is a hard limit: no profile and no stage exceeds it. The
mapper smoothing (tau >= MIN_TAU) comes on top. The temporal step always runs on the sRGB-coded
values (no gamma before slew): in linear light a step near black would be a much larger jump in sRGB.

Quality stages (Tuning, each switchable; profiles are plain parameter sets, PROFILES):
- linear: interpolate between fields and average l/r in linear light instead of sRGB.
- accent: saturation stretch. Exists for completeness; every profile keeps it at 0 (rule: no
  saturation boost). Live-settable up to 0.5 through the control plane, never by default.
- adapt: adaptive brightness from the scene brightness (mean of all edges, slowly smoothed);
  dark scenes are never lifted.
- black: black level preservation, fields below this linear luminance go softly to black.
- smooth: adaptive low-pass whose time constant falls with the size of the change; always <= slew <= SLEW.
- level: overall strength (night).
Sampling depth, letterbox and field averaging are the sender's job.

Without a sender (pause, end, stop, timeout) the lamp fades slowly to IDLE.
Colours: sRGB/255 like Stripes (the engine passes values to the lamp unchanged).
The receiver is any source with current() -> Frame | None (sources.alp.Receiver, sources.procedural).
"""
import math
from dataclasses import asdict, dataclass, fields, replace
from typing import Sequence

from ..engine.field import RGB, Effect, Point

SLEW = 2.0          # share of the full swing per second, per channel - hard limit
IDLE_SLEW = 0.4     # fade-out after the end: 2.5 s for the full swing
IDLE = (0.08, 0.04, 0.12)   # very dark, slightly violet (like a dark film scene) while nothing plays
SCENE_TAU = 1.5     # s; smoothing of the scene brightness for adapt
GREY = 0.18         # linear luminance adapt pulls towards (mid grey)
DARK = 0.02         # adapt never lifts scenes below this
GAIN = (0.6, 1.6)   # limits of adapt


@dataclass
class Tuning:
    name: str = "baseline"
    linear: bool = False
    accent: float = 0.0     # 0 … 0.5
    adapt: float = 0.0      # 0 … 1
    black: float = 0.0      # linear luminance, e.g. 0.01
    smooth: bool = False
    slew: float = SLEW
    calm: float = 0.4       # s; time constant of smooth for small changes
    knee: float = 0.15      # change (share) from which smooth no longer brakes
    level: float = 1.0

    def processing(self) -> bool:
        return bool(self.accent or self.adapt or self.black or self.level != 1.0)

    def set(self, profile: str | None = None, **over) -> "Tuning":
        """Load a profile and/or change single stages, in place (running effects see it at once).
        Unknown profile -> KeyError, unknown stage -> TypeError; limits are enforced."""
        base = replace(PROFILES[profile]) if profile else self
        bad = set(over) - ({f.name for f in fields(self)} - {"name"})
        if bad:
            raise TypeError(f"unbekannt: {', '.join(sorted(bad))}")
        new = replace(base, **over)
        new.name = (profile or self.name.rstrip("*")) + ("*" if over or (not profile and self.name.endswith("*")) else "")   # * = modified
        new.accent = max(0.0, min(0.5, float(new.accent)))
        new.adapt = max(0.0, min(1.0, float(new.adapt)))
        new.black = max(0.0, min(0.1, float(new.black)))
        new.slew = max(0.1, min(SLEW, float(new.slew)))
        new.calm = max(0.0, min(2.0, float(new.calm)))
        new.knee = max(0.01, float(new.knee))
        new.level = max(0.05, min(1.0, float(new.level)))
        new.linear, new.smooth = bool(new.linear), bool(new.smooth)
        for f in fields(self):
            setattr(self, f.name, getattr(new, f.name))
        return self

    def dict(self) -> dict:
        return asdict(self)


PROFILES = {   # parameters only; baseline = reference default; accent 0 everywhere (rule: no saturation boost)
    "baseline": Tuning("baseline"),
    "cinema": Tuning("cinema", linear=True, adapt=0.3, black=0.008, smooth=True,
                     calm=0.5),
    "vivid": Tuning("vivid", linear=True, adapt=0.2, black=0.004, smooth=True,
                    calm=0.3),
    "night": Tuning("night", linear=True, adapt=0.5, black=0.012, smooth=True,
                    slew=1.2, calm=0.8, level=0.5),
    "gaming": Tuning("gaming", linear=True, black=0.004, smooth=True, calm=0.12,
                     knee=0.08),
}


# ------------------------------------------------------------ colour space and stages

def to_lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def to_srgb(c: float) -> float:
    c = max(0.0, min(1.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def luma(c: Sequence[float]) -> float:
    """Relative luminance (BT.709) of a linear RGB."""
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _lin(col):
    return [to_lin(v) for v in col]


def _srgb(col):
    return [to_srgb(v) for v in col]


def resample(fields_: Sequence[Sequence[float]], n: int) -> list[list[float]]:
    """Edge with len(fields) fields onto n fields, linear over the field centres."""
    return [list(at(fields_, (i + 0.5) / n)) for i in range(n)]


def at(fields_: Sequence[Sequence[float]], y: float) -> RGB:
    """Colour of the edge at height y (0 bottom ... 1 top), field centres at (i + 0.5) / n."""
    n = len(fields_)
    p = max(0.0, min(n - 1.0, y * n - 0.5))
    i = min(int(p), n - 2) if n > 1 else 0
    f = p - i if n > 1 else 0.0
    a, b = fields_[i], fields_[min(i + 1, n - 1)]
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f)


def _sides(edges: dict) -> tuple[list, list]:
    """l and r of a frame, sRGB/255. One side missing: the other applies; both missing: one field from t+b."""
    def norm(cols):
        return [[c / 255 for c in col] for col in cols]
    left, right = edges.get("l"), edges.get("r")
    if not left and not right:
        cols = (edges.get("t") or []) + (edges.get("b") or [])
        mean = [sum(c[j] for c in cols) / len(cols) for j in range(3)]
        left = right = [mean]
    return norm(left or right), norm(right or left)


def scene_luma(edges: dict) -> float:
    """Scene brightness: mean linear luminance of all sent edge fields (stand-in for the
    whole picture, which ALP does not carry)."""
    cols = [c for k in ("l", "r", "t", "b") for c in (edges.get(k) or [])]
    if not cols:
        return 0.0
    return sum(luma([to_lin(v / 255) for v in c]) for c in cols) / len(cols)


def black_level(c: list[float], black: float) -> list[float]:
    """Below black -> black, softly back to full up to 2*black (linear)."""
    if black <= 0:
        return c
    y = luma(c)
    k = 0.0 if y <= black else min(1.0, (y - black) / black)
    return [v * k for v in c]


def accentuate(c: list[float], amount: float) -> list[float]:
    """Stretch chroma by amount*saturation around the luminance: grey stays grey."""
    hi, lo = max(c), min(c)
    if amount <= 0 or hi <= 0:
        return c
    y = luma(c)
    k = 1 + amount * (hi - lo) / hi
    out = [y + (v - y) * k for v in c]
    lo2 = min(out)
    if lo2 < 0:   # never below 0: stretch chroma only as far as it fits
        s = y / (y - lo2) if y > lo2 else 0.0
        out = [y + (v - y) * s for v in out]
    return _fit(out)


def _fit(c: list[float]) -> list[float]:
    """Above 1 -> scale the whole RGB (hue stays)."""
    hi = max(c)
    return [v / hi for v in c] if hi > 1 else [max(0.0, v) for v in c]


def adapt_gain(scene: float, strength: float) -> float:
    if strength <= 0 or scene <= 0:
        return 1.0
    g = (GREY / scene) ** strength
    if scene < DARK:
        g = min(g, 1.0)
    return max(GAIN[0], min(GAIN[1], g))


# ------------------------------------------------------------ effect

class Ambient(Effect):
    def __init__(self, receiver, tuning: Tuning | None = None):
        self.receiver = receiver
        self.tuning = tuning or Tuning()
        self.left: list[list[float]] = [list(IDLE)]     # shown, sRGB
        self.right: list[list[float]] = [list(IDLE)]
        self.src: str | None = None
        self.seq: int | None = None
        self.analyzed = 0                           # new frames that went into a target
        self.scene: float | None = None             # smoothed scene luminance (linear)
        self.gain = 1.0

    def advance(self, dt: float) -> None:
        tu = self.tuning
        f = self.receiver.current()
        prev = (self.src, self.seq)
        self.src = f.src if f else None
        if f is None:
            self.seq = None
            self.left = _step(self.left, [list(IDLE)] * len(self.left), IDLE_SLEW * dt)   # keep field count
            self.right = _step(self.right, [list(IDLE)] * len(self.right), IDLE_SLEW * dt)
            return
        if (f.src, f.seq) != prev:
            self.analyzed += 1
        self.seq = f.seq
        s = scene_luma(f.edges)
        self.scene = s if self.scene is None else self.scene + (s - self.scene) * min(1.0, dt / SCENE_TAU)
        target_l, target_r = _sides(f.edges)
        self.gain = 1.0
        if tu.processing():
            self.gain = adapt_gain(self.scene, tu.adapt) * tu.level
            target_l = [self._process(c) for c in target_l]
            target_r = [self._process(c) for c in target_r]
        step = _step_adaptive if tu.smooth else _step_fixed
        self.left = step(self.left, target_l, tu, dt)
        self.right = step(self.right, target_r, tu, dt)

    def _process(self, srgb: list[float]) -> list[float]:
        """sRGB field -> target colour (sRGB), computed linear: black level, accent, brightness."""
        tu = self.tuning
        c = _lin(srgb)
        c = black_level(c, tu.black)
        c = accentuate(c, tu.accent)
        return _srgb(_fit([v * self.gain for v in c]))

    def sample(self, points: Sequence[Point]) -> list[RGB]:
        ip = at_linear if self.tuning.linear else at
        out = []
        for x, y in points:
            if x < 0:
                out.append(ip(self.left, y))
            elif x > 0:
                out.append(ip(self.right, y))
            else:
                a, b = ip(self.left, y), ip(self.right, y)
                out.append(_blend(a, b, 0.5, self.tuning.linear))
        return out

    def stats(self) -> dict:
        return {"profile": self.tuning.name, "src": self.src, "analyzed": self.analyzed,
                "scene": round(self.scene, 4) if self.scene is not None else None,
                "gain": round(self.gain, 3)}


def _blend(a, b, f: float, linear: bool) -> RGB:
    if not linear:
        return tuple(x + (y - x) * f for x, y in zip(a, b))
    return tuple(to_srgb(to_lin(x) + (to_lin(y) - to_lin(x)) * f) for x, y in zip(a, b))


def at_linear(fields_: Sequence[Sequence[float]], y: float) -> RGB:
    """Like at(), but mixed between fields in linear light (sRGB in and out)."""
    n = len(fields_)
    p = max(0.0, min(n - 1.0, y * n - 0.5))
    i = min(int(p), n - 2) if n > 1 else 0
    f = p - i if n > 1 else 0.0
    return _blend(fields_[i], fields_[min(i + 1, n - 1)], f, True)


def _step_fixed(shown, target, tu: "Tuning", dt: float):
    return _step(shown, target, min(tu.slew, SLEW) * dt)


def _step(shown: list[list[float]], target: list[list[float]], d: float) -> list[list[float]]:
    """Shown -> target, at most d per channel. Other field count: resample shown first (no jump)."""
    if len(shown) != len(target):
        shown = resample(shown, len(target))
    return [[s + max(-d, min(d, t - s)) for s, t in zip(sc, tc)] for sc, tc in zip(shown, target)]


def _step_adaptive(shown, target, tu: Tuning, dt: float):
    """Low-pass per field, time constant calm*(1 - change/knee): noise is damped, a scene
    change runs unbraked up to the limit slew (<= SLEW) per channel and second."""
    if len(shown) != len(target):
        shown = resample(shown, len(target))
    cap = min(tu.slew, SLEW) * dt
    out = []
    for sc, tc in zip(shown, target):
        delta = max(abs(t - s) for s, t in zip(sc, tc))
        tau = tu.calm * max(0.0, 1 - delta / tu.knee)
        k = 1.0 if tau <= 0 else 1 - math.exp(-dt / tau)
        out.append([s + max(-cap, min(cap, (t - s) * k)) for s, t in zip(sc, tc)])
    return out

"""Device: where a lamp samples the field and how colour reaches its hardware safely.

Order per frame (docs/spec/engine.md "Mapping"):
  temporal smoothing (EMA, on the values as they come: sRGB-coded) -> curve -> floor
  -> white balance (gain per channel) -> brightness -> gamma (always 1) -> round to 0..255.

curve: "codes" (default) sends the sRGB code as drive value; "srgb" decodes it with the sRGB EOTF
(drive value = linear light); a number p gives code**p (1 = codes, ~2.2 ~ srgb). The curve acts on
the smoothed code; gain and brightness scale the light afterwards: 255 * T(code) * gain * brightness.
floor: after the curve every field is filled up with white to the floor,
T(code) + max(0, f - max_channel T): black shows dimmed (white-balanced) white, a field whose
brightest channel is already >= f stays unchanged; floor 0 is the plain expression.
Smoothing is the central flash guard: time constant tau >= MIN_TAU, a full bright/dark change
takes at least ~3*tau. Effects may jump, the lamp may not. This is NOT a complete guard against
repeated flashes: an effect that swings fully slower than ~3*tau passes almost undamped. Effects
must keep the limit (<= 3 large changes/s) themselves; the mapper only catches jumps.

gamma exists for bit-compatibility of the reference tests only. The engine never sets it
(rule: no gamma before slew; the curve sits after slew and EMA in the place of gamma).
"""
import math
from typing import Sequence

from .field import RGB, Point

MIN_TAU = 0.1    # s; 3*tau ~ 0.3 s -> at most ~3 large changes per second (WCAG)
CURVE_MAX = 4.0  # largest exponent for curve
FLOOR_MAX = 0.5  # largest floor (share of white)
TAU_MAX = 2.0    # s; longest smoothing config or API may set


def parse_curve(v) -> str | float:
    """"codes" | "srgb" | exponent in (0, CURVE_MAX]; 1 and "1" become "codes". Else ValueError."""
    if isinstance(v, str) and v.strip().lower() in ("codes", "srgb"):
        return v.strip().lower()
    if isinstance(v, bool):
        raise ValueError(f"curve: {v!r}")
    try:
        p = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"curve: {v!r} (codes, srgb or exponent)") from None
    if not 0 < p <= CURVE_MAX:
        raise ValueError(f"curve: {p} outside (0, {CURVE_MAX}]")
    return "codes" if p == 1 else p


def parse_tau(v) -> float:
    """Smoothing in s, MIN_TAU..TAU_MAX (MIN_TAU is the flash guard, never below). Else ValueError."""
    if isinstance(v, bool):
        raise ValueError(f"tau: {v!r}")
    try:
        t = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"tau: {v!r} (seconds {MIN_TAU}..{TAU_MAX})") from None
    if not MIN_TAU <= t <= TAU_MAX:
        raise ValueError(f"tau: {t} outside [{MIN_TAU}, {TAU_MAX}]")
    return t


def parse_floor(v) -> float:
    """Floor 0..FLOOR_MAX (share of white the lamp never goes below). Else ValueError."""
    if isinstance(v, bool):
        raise ValueError(f"floor: {v!r}")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"floor: {v!r} (number 0..{FLOOR_MAX})") from None
    if not 0 <= f <= FLOOR_MAX:
        raise ValueError(f"floor: {f} outside [0, {FLOOR_MAX}]")
    return f


def _eotf(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def transfer(curve: str | float):
    """Code (0..1, sRGB) -> relative drive value (0..1)."""
    if curve == "srgb":
        return _eotf
    return lambda c: c ** curve


class Device:
    def __init__(self, backend, points: Sequence[Point], brightness: float = 0.5,
                 tau: float = 0.18, gamma: float = 1.0, gain: Sequence[float] = (1.0, 1.0, 1.0)):
        self.backend = backend
        self.points = list(points)
        self.brightness = brightness
        self.tau = max(MIN_TAU, tau)
        self.gamma = gamma
        self.gain = [max(0.0, min(1.0, float(g))) for g in gain]
        self.calibrate = True
        self.curve: str | float = "codes"
        self.floor = 0.0        # share of white; black stays dimmed white
        self.out: list[list[float]] = [[0.0, 0.0, 0.0] for _ in self.points]   # fades in from black
        # maintained by the Runtime (simulation time, counters)
        self.ready_t = 0.0      # send from here on (driver warm-up)
        self.last: list[int] | None = None
        self.sent_t = -1e9
        self.rendered = self.sent = self.errors = self.unchanged = 0
        self.active = 0.0       # s of simulation time in which sending was allowed (fps denominator)

    def adopt(self, prev: "Device"):
        """Take over a running lamp from another effect: no restart, smooth transition."""
        if len(prev.out) == len(self.out):
            self.out = [o[:] for o in prev.out]
        self.ready_t, self.last, self.sent_t = prev.ready_t, prev.last, prev.sent_t

    def map(self, colors: Sequence[RGB], dt: float) -> list[int]:
        k = 1 - math.exp(-dt / self.tau)
        b = max(0.0, min(1.0, self.brightness))
        g = self.gain if self.calibrate else (1.0, 1.0, 1.0)
        t = None if self.curve == "codes" else transfer(self.curve)
        f = self.floor
        raw = []
        for o, c in zip(self.out, colors):
            vs = []
            for j in range(3):
                o[j] += (max(0.0, min(1.0, c[j])) - o[j]) * k
                vs.append(o[j] if t is None else t(o[j]))   # codes: exactly the plain expression
            if f:                                   # floor after curve, before white balance:
                w = max(0.0, f - max(vs))           # fill with white up to f only, colours >= f stay
                vs = [v + w for v in vs]
            for j in range(3):
                raw.append(round(255 * (vs[j] * g[j] * b) ** (1 / self.gamma)))
        return raw

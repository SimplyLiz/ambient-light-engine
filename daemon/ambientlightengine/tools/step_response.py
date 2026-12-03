"""Step response of the ambient chain, offline: real Ambient effect, real Device, real Runtime.tick.

No network: a procedural source delivers ALP frames on a 10 Hz grid (all edges one colour), a fake
driver collects the RGB8 frames. The Runtime ticks at FPS (20 Hz, dt 50 ms). Tapped per tick
(segment 0, the channel with the largest step):

  alp    target value of the frame (code/255)
  slew   Ambient.sample (after SLEW 2/s, sRGB code)
  ema    Device.out after map (temporal smoothing tau, code)
  curve  T(ema) (codes: = ema, exponent: ema**p)
  floor  after the floor (+ gain 1, brightness 1): drive value 0..1
  rgb8   sent byte/255 (the tool checks it is round(255*floor))

Time: t = 0 is the arrival of the step frame, exactly on a tick boundary; the first tick that sees it
ends at 50 ms. tNN = first tick at which the stage reached NN % of its own swing; in brackets linearly
interpolated between ticks. Device.map and Ambient.sample are wrapped by the tool only.

    python -m ambientlightengine.tools.step_response            # table
    python -m ambientlightengine.tools.step_response --trace A black-white
"""
import argparse

from ..effects.ambient import Ambient, Tuning
from ..engine.mapper import Device, transfer
from ..engine.placement import points
from ..engine.runtime import Runtime
from ..sources.procedural import ProceduralSource

FPS = 20
ALP_HZ = 10
SETTLE = 3.0      # s on the start value before the step
AFTER = 2.0       # s after the step
STAGES = ("alp", "slew", "ema", "curve", "floor", "rgb8")

CONFIGS = {        # floor 0.03, brightness 1, gain 1, profile baseline (reference table, a296d40)
    "A": (1.6, 0.18), "B": ("codes", 0.18), "C": (1.6, 0.10), "D": (1.6, 0.13),
}
REFERENCE = ("R", 1.4, 0.10, 0.04)   # calibration accepted on real lamps: curve, tau, floor
W, K, R, G1, G2 = (255, 255, 255), (0, 0, 0), (255, 0, 0), (64, 64, 64), (128, 128, 128)
STEPS = {
    "black-white": (K, W), "white-black": (W, K), "black-red": (K, R), "red-black": (R, K),
    "grey25-50": (G1, G2), "grey50-25": (G2, G1),
}


class FakeBackend:
    warmup = 0.0

    def __init__(self):
        self.shown: list[list[int]] = []

    def start(self):
        pass

    def stop(self):
        pass

    def show(self, rgb):
        self.shown.append(list(rgb))
        return True


def run(curve, tau, a, b, floor=0.03):
    """-> (traces per stage [(t, value)], channel, sent frames, computed ticks after the step)."""
    rx, be = ProceduralSource("step", ALP_HZ), FakeBackend()
    eff = Ambient(rx, Tuning().set("baseline"))
    dev = Device(be, points(7, {"side": "l"}), brightness=1.0, tau=tau)
    dev.curve, dev.floor = curve, floor
    ch = max(range(3), key=lambda j: abs(b[j] - a[j]))
    t_of = transfer(curve) if curve != "codes" else (lambda c: c)
    tap: dict = {}

    orig_sample, orig_map = eff.sample, dev.map

    def sample(pts):
        out = orig_sample(pts)
        tap["slew"] = out[0][ch]
        return out

    def dmap(colors, dt):
        raw = orig_map(colors, dt)
        vs = [t_of(v) for v in dev.out[0]]
        w = max(0.0, floor - max(vs)) if floor else 0.0
        tap["ema"], tap["curve"], tap["floor"] = dev.out[0][ch], vs[ch], vs[ch] + w
        tap["rgb8"] = raw[ch] / 255
        assert raw[ch] == round(255 * tap["floor"]), (raw[ch], tap["floor"])
        return raw

    eff.sample, dev.map = sample, dmap
    rt = Runtime(FPS)
    rt.play("step", eff, {"lamp": dev})
    dt = 1 / FPS
    n_settle, n_after = round(SETTLE * FPS), round(AFTER * FPS)
    per = round(FPS / ALP_HZ)
    trace = {s: [] for s in STAGES}
    sent0 = 0
    for k in range(-n_settle, n_after):
        if k % per == 0:                        # ALP frame on the 10 Hz grid, step at k = 0
            rx.send(a if k < 0 else b)
        if k == 0:
            sent0 = len(be.shown)
        rt.tick(dt)
        tap["alp"] = rx.frame.edges["l"][0][ch] / 255
        t = (k + 1) * dt                        # state at the end of the tick
        for s in STAGES:
            trace[s].append((t, tap[s]))
    return trace, ch, be.shown[sent0:], n_after


def crossings(tr, pcts=(10, 50, 90)):
    """tNN in ms per percentage: (first tick, interpolated). Swing on the stage's own scale."""
    v0 = [v for t, v in tr if t <= 0][-1]
    v1 = tr[-1][1]
    span = v1 - v0
    out = {}
    for p in pcts:
        out[p] = None
        if abs(span) < 1e-9:
            continue
        prev = (0.0, 0.0)
        for t, v in tr:
            if t <= 0:
                continue
            q = (v - v0) / span
            if q >= p / 100 - 1e-9:
                tp, qp = prev
                ti = tp + (t - tp) * (p / 100 - qp) / (q - qp) if q > qp else t
                out[p] = (round(t * 1000), round(ti * 1000))
                break
            prev = (t, q)
    return out


def first_drive(tr, level, rising):
    """ms from which the sent drive value is >= level (rising) or <= level (falling)."""
    for t, v in tr:
        if t > 0 and (v >= level - 1e-9 if rising else v <= level + 1e-9):
            return round(t * 1000)
    return None


def fmt(c):
    return "   –    " if c is None else f"{c[0]:4d}({c[1]:3d})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", nargs=2, metavar=("CONFIG", "STEP"))
    args = ap.parse_args()
    if args.trace:
        cfg, step = args.trace
        if cfg == REFERENCE[0]:
            tr, ch, _, _ = run(REFERENCE[1], REFERENCE[2], *STEPS[step], floor=REFERENCE[3])
        else:
            tr, ch, _, _ = run(*CONFIGS[cfg], *STEPS[step])
        print("t_ms " + " ".join(f"{s:>6}" for s in STAGES))
        for i, (t, _) in enumerate(tr["alp"]):
            if -0.2 < t <= 1.2:
                print(f"{round(t * 1000):4d} " + " ".join(f"{tr[s][i][1]:6.3f}" for s in STAGES))
        return
    print(f"Runtime {FPS} Hz, ALP {ALP_HZ} Hz, floor 0.03, brightness 1, gain 1, baseline. "
          "t10/t50/t90 in ms: first tick (interpolated)")
    rows = [(name, curve, tau, 0.03) for name, (curve, tau) in CONFIGS.items()] + [REFERENCE]
    for name, curve, tau, floor in rows:
        print(f"\n{name}: curve {curve}, tau {tau}" + (f", floor {floor}" if floor != 0.03 else ""))
        for step, (a, b) in STEPS.items():
            tr, ch, shown, n = run(curve, tau, a, b, floor)
            rising = b[ch] > a[ch]
            cells = []
            for s in ("slew", "ema", "curve", "rgb8"):
                c = crossings(tr[s])
                cells.append(f"{s} " + "/".join(fmt(c[p]) for p in (10, 50, 90)))
            extra = ""
            if a == K:
                extra = f"  >=5% drive from {first_drive(tr['rgb8'], 0.05, True)} ms"
            elif b == K:
                extra = f"  <=5% drive from {first_drive(tr['rgb8'], 0.05, False)} ms"
            print(f"  {step:12s} " + " | ".join(cells) + extra
                  + f"  [sent {len(shown)}/{n} ticks in {AFTER:g} s]")


if __name__ == "__main__":
    main()

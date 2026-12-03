#!/usr/bin/env python3
"""Generate the conformance vectors (conformance/*.json) from an implementation of the engine.

    python3 conformance/generate.py --reference <reference-tree>    # the vectors in the repo
    python3 conformance/generate.py --daemon --check                          # daemon must match them

The committed vectors were generated from the reference implementation (the private installation the
engine was extracted from). Inputs are written out explicitly (no seeds a non-Python implementation
would have to reproduce); outputs are what the reference computed. Format: conformance/README.md.
Never writes into the reference tree (bytecode off).
"""
import argparse
import json
import math
import random
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
SUITES = ("mapping", "calibration", "ambient", "step_response", "session")
DT = 0.05


# ------------------------------------------------------------------ implementations

def reference_impl(root: Path):
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(root / "server"), str(root / "tools")]
    from light import alp, ambient, fire, mapper, runtime, stripes  # noqa: PLC0415
    import pattern  # noqa: PLC0415
    import step_response  # noqa: PLC0415
    return SimpleNamespace(
        name="reference", mapper=mapper, ambient=ambient, alp=alp, runtime=runtime, fire=fire, stripes=stripes,
        points=pattern.points, step=step_response)


def daemon_impl():
    sys.path.insert(0, str(HERE.parent / "daemon"))
    from ambientlightengine.effects import ambient, fire, stripes  # noqa: PLC0415
    from ambientlightengine.engine import mapper, runtime  # noqa: PLC0415
    from ambientlightengine.engine.placement import points  # noqa: PLC0415
    from ambientlightengine.sources import alp  # noqa: PLC0415
    from ambientlightengine.tools import step_response  # noqa: PLC0415
    return SimpleNamespace(
        name="daemon", mapper=mapper, ambient=ambient, alp=alp, runtime=runtime, fire=fire, stripes=stripes,
        points=points, step=step_response)


class Sink:
    """Driver stand-in: records frames, no warm-up unless given."""

    def __init__(self, warmup=0.0):
        self.warmup = warmup
        self.shown = []

    def start(self):
        pass

    def stop(self):
        pass

    def show(self, rgb):
        self.shown.append(list(rgb))
        return True


class Source:
    """Frame source driven by the vectors: current() returns the frame set for this tick or None."""

    def __init__(self, impl):
        self.impl, self.frame = impl, None

    def set(self, f):
        if f is None:
            self.frame = None
        else:
            self.frame = self.impl.alp.Frame(f["src"], f["seq"], float(f.get("hz", 10)),
                                             {k: [tuple(c) for c in v] for k, v in f["edges"].items()})

    def current(self, now=None):
        return self.frame


def header(suite, impl, description):
    return {"format": "ambientlightengine-conformance", "version": 1, "suite": suite,
            "generated_by": impl.name, "description": description,
            "tolerance": {"float_abs": 1e-9, "bytes": "exact"}}


def jcurve(c):
    return c                     # "codes" | "srgb" | number


# ------------------------------------------------------------------ mapping

def mapping(impl):
    m = impl.mapper
    r = random.Random(20261202)
    out = header("mapping", impl, "Device.map (EMA -> curve -> floor -> gain -> brightness -> round), transfer "
                                  "curves, value parsing, placement points, edge interpolation.")
    out["transfer"] = [{"curve": c, "codes": list(range(256)),
                        "drive": [m.transfer(c)(i / 255) for i in range(256)]} for c in ("srgb", 1.4, 1.6, 2.2)]
    parse_inputs = {
        "curve": ["SRGB", " codes ", "codes", 1, "1.0", "2.2", 1.4, 4, 0, -1, 5, None, True, [2], "gamma"],
        "floor": ["0.06", 0, 0.04, 0.5, -0.1, 0.6, "x", None, True],
        "tau": [0.1, "0.13", 2, 0.09, 2.5, "x", None, False],
    }
    out["parse"] = []
    for key, vals in parse_inputs.items():
        fn = getattr(m, f"parse_{key}")
        for v in vals:
            try:
                res = {"value": fn(v)}
            except ValueError:
                res = {"error": True}
            out["parse"].append({"key": key, "input": v, **res})
    out["points"] = [{"n": n, "placement": p, "points": [list(x) for x in impl.points(n, p)]}
                     for n, p in ((7, None), (7, {"side": "l"}), (7, {"side": "r", "reverse": True}),
                                  (2, {"side": "r", "reverse": True}), (13, {}), (1, {"side": "l"}))]
    cases = []
    for curve, floor, gain, bright, tau, calibrate in (
            ("codes", 0.0, [1, 1, 1], 0.5, 0.18, True), ("codes", 0.03, [1, 0.8, 0.6], 1.0, 0.1, True),
            ("srgb", 0.0, [1, 1, 1], 1.0, 0.18, True), ("srgb", 0.06, [1, 0.5, 0.25], 0.7, 0.13, True),
            (1.4, 0.04, [1, 1, 1], 1.0, 0.1, True), (1.4, 0.04, [0.9, 1, 0.8], 0.6, 0.1, False),
            (1.6, 0.03, [1, 1, 1], 1.0, 0.18, True), (2.2, 0.0, [1, 1, 1], 0.3, 2.0, True)):
        steps = []
        for _ in range(40):
            dt = r.choice((0.02, 0.05, 0.05, 0.1, 0.25))
            steps.append({"dt": dt, "colors": [[round(r.uniform(-0.1, 1.1), 6) for _ in range(3)] for _ in range(7)]})
        d = m.Device(Sink(), [(0.0, (i + 0.5) / 7) for i in range(7)], brightness=bright, tau=tau, gain=gain)
        d.curve, d.floor, d.calibrate = curve, floor, calibrate
        for s in steps:
            s["out"] = d.map([tuple(c) for c in s["colors"]], s["dt"])
        cases.append({"device": {"curve": curve, "floor": floor, "gain": gain, "brightness": bright, "tau": tau,
                                 "calibrate": calibrate, "segments": 7}, "steps": steps})
    out["device"] = cases
    a = impl.ambient
    fields = [[[1, 0, 0], [0, 1, 0]], [[0.2, 0.4, 0.6]], [[0, 0, 0], [0.5, 0.5, 0.5], [1, 1, 1], [0.1, 0.9, 0.3]]]
    ys = [0.0, 0.1, 0.25, 0.5, 0.6, 0.9, 1.0]
    out["edge"] = [{"fields": f, "y": ys, "at": [list(a.at(f, y)) for y in ys],
                    "at_linear": [list(a.at_linear(f, y)) for y in ys],
                    "resample7": a.resample(f, 7)} for f in fields]
    return out


# ------------------------------------------------------------------ calibration

def calibration(impl):
    m = impl.mapper
    out = header("calibration", impl, "Steady state of Device.map per code (400 steps of 50 ms, tau 0.1): what a "
                                      "lamp receives for a settled grey code, per curve/floor/gain/brightness. "
                                      "Includes the calibration accepted on real lamps (curve 1.4, floor 0.04, tau 0.10).")
    out["reference_calibration"] = {"curve": 1.4, "floor": 0.04, "tau": 0.10,
                                    "note": "accepted on two H6076 lamps; example values, not a default"}
    tables = []
    for curve, floor, gain, bright in (("codes", 0.0, [1, 1, 1], 1.0), ("srgb", 0.0, [1, 1, 1], 1.0),
                                       (1.4, 0.04, [1, 1, 1], 1.0), (1.4, 0.04, [1, 1, 1], 0.5),
                                       (1.6, 0.03, [1, 1, 1], 1.0), (1.4, 0.04, [1.0, 0.8, 0.5], 1.0),
                                       ("srgb", 0.06, [1, 1, 1], 0.5)):
        rows = []
        for code in range(256):
            d = m.Device(Sink(), [(0.0, 0.5)], brightness=bright, tau=0.1, gain=gain)
            d.curve, d.floor = curve, floor
            c = code / 255
            for _ in range(400):
                raw = d.map([(c, c, c)], DT)
            rows.append(raw)
        tables.append({"curve": curve, "floor": floor, "gain": gain, "brightness": bright, "tau": 0.1,
                       "steps": 400, "dt": DT, "codes": list(range(256)), "out": rows})
    out["steady"] = tables
    return out


# ------------------------------------------------------------------ ambient

def _frame(seq, l=None, r=None, edges=None):
    e = dict(edges or {})
    if l is not None:
        e["l"] = l
    if r is not None:
        e["r"] = r
    return {"src": "conformance", "seq": seq, "hz": 10, "edges": e}


def ambient_scenario():
    """Per tick (50 ms): the frame current() returns (None = no sender). Frames change every 2 ticks."""
    r = random.Random(7)
    K, W, R, B = [0, 0, 0], [255, 255, 255], [255, 0, 0], [0, 0, 255]
    frames = []
    seq = 0

    def hold(f_args, n_frames):
        nonlocal seq
        for _ in range(n_frames):
            seq += 1
            f = _frame(seq, **f_args)
            frames.extend([f, f])

    hold({"l": [K] * 4, "r": [K] * 4}, 10)                              # settle black
    hold({"l": [W] * 4, "r": [W] * 4}, 6)                               # full step
    for i in range(8):                                                  # 10 Hz strobe
        hold({"l": [W if i % 2 else K] * 4, "r": [K] * 4}, 1)
    hold({"l": [R, R, B, B], "r": [W]}, 6)                              # sides, orientation
    hold({"l": [[200, 40, 10]] * 7, "r": [[30, 200, 120]] * 7}, 6)      # field count 4 -> 7
    for _ in range(8):                                                  # noise
        hold({"l": [[128 + r.randint(-8, 8)] * 3] * 7, "r": [[60 + r.randint(-4, 4)] * 3] * 7}, 1)
    hold({"edges": {"t": [R], "b": [B]}}, 4)                            # top/bottom only
    hold({"l": [[20, 10, 5]] * 7, "r": [[5, 5, 30]] * 7}, 4)            # dark scene
    frames.extend([None] * 30)                                          # sender gone: fade to IDLE
    return frames


def ambient(impl):
    a = impl.ambient
    pts = [(-1.0, (i + 0.5) / 7) for i in range(7)] + [(1.0, (i + 0.5) / 7) for i in range(7)] + \
          [(0.0, (i + 0.5) / 7) for i in range(7)]
    frames = ambient_scenario()
    out = header("ambient", impl, "Ambient effect per profile: frame per tick in, samples (sRGB code 0..1) at 21 "
                                  "points out (left lamp, right lamp, middle lamp; 7 segments each), plus scene "
                                  "luminance and adapt gain. dt = 0.05 s per tick.")
    out["dt"] = DT
    out["points"] = [list(p) for p in pts]
    out["frames"] = frames
    out["profiles"] = []
    for name in a.PROFILES:
        src = Source(impl)
        fx = a.Ambient(src, a.Tuning().set(name))
        samples, scene, gain = [], [], []
        for f in frames:
            src.set(f)
            fx.advance(DT)
            samples.append([list(c) for c in fx.sample(pts)])
            scene.append(fx.scene)
            gain.append(fx.gain)
        out["profiles"].append({"profile": name, "tuning": a.PROFILES[name].dict(), "samples": samples,
                                "scene": scene, "gain": gain})
    return out


# ------------------------------------------------------------------ step response

def step_response(impl):
    s = impl.step
    out = header("step_response", impl, "Step response of the ambient chain (reference a296d40): Runtime at 20 Hz, "
                                        "ALP frames on a 10 Hz grid (4 fields per edge, all one colour), left lamp "
                                        "7 segments, segment 0, channel with the largest step, profile baseline, "
                                        "brightness 1, gain 1. Settle 3 s on the start colour, step at t = 0 on a "
                                        "tick boundary, 2 s after. Traces from t = -0.1 s.")
    out["setup"] = {"fps": 20, "alp_hz": 10, "settle_s": 3.0, "after_s": 2.0, "fields": 4, "segments": 7,
                    "segment": 0, "side": "l", "profile": "baseline", "brightness": 1.0, "gain": [1, 1, 1]}
    configs = [(k, c, t, 0.03) for k, (c, t) in s.CONFIGS.items()] + [("R", 1.4, 0.10, 0.04)]
    out["cases"] = []
    for name, curve, tau, floor in configs:
        for step, (a, b) in s.STEPS.items():
            tr, ch, shown, n = s.run(curve, tau, a, b, floor)
            keep = [i for i, (t, _) in enumerate(tr["alp"]) if t > -0.1 - 1e-9]
            rising = b[ch] > a[ch]
            case = {"config": name, "curve": curve, "tau": tau, "floor": floor, "step": step, "from": list(a),
                    "to": list(b), "channel": ch,
                    "t": [round(tr["alp"][i][0], 6) for i in keep],
                    "trace": {st: [tr[st][i][1] for i in keep] for st in s.STAGES},
                    "crossings_ms": {st: {str(p): list(v) if v else None for p, v in s.crossings(tr[st]).items()}
                                     for st in ("slew", "ema", "curve", "rgb8")},
                    "first_drive_5pct_ms": s.first_drive(tr["rgb8"], 0.05, rising) if (a == s.K or b == s.K) else None,
                    "sent_after_step": len(shown), "ticks_after_step": n,
                    "frames_after_step": shown}
            out["cases"].append(case)
    return out


# ------------------------------------------------------------------ session timing

def session(impl):
    rt_mod, alp = impl.runtime, impl.alp
    out = header("session", impl, "Timing of the clock and of ALP sender arbitration: warm-up gating, dedupe and "
                                  "keepalive of unchanged frames, ALP parse validity, live/stale/stop/timeout and "
                                  "first-sender-keeps-the-light.")
    out["constants"] = {"keepalive_s": rt_mod.KEEPALIVE, "max_step_s": rt_mod.MAX_STEP,
                        "alp_timeout_s": alp.TIMEOUT, "alp_max_fields": alp.MAX_FIELDS, "alp_max_bytes": alp.MAX_BYTES,
                        "govee_warmup_s": 1.0, "fps": 20}
    # clock: a static stripe (dedupe + keepalive) and a fading ambient (changes every tick, then settles)
    runs = []
    st = impl.stripes.Stripes([[10, 20, 30], [200, 100, 0]])
    rt = rt_mod.Runtime(20)
    sink = Sink(warmup=1.0)
    d = impl.mapper.Device(sink, [(0.0, (i + 0.5) / 7) for i in range(7)], brightness=1.0, tau=0.1)
    rt.play("s", st, {"lamp": d})
    ticks = []
    for _ in range(200):
        n = len(sink.shown)
        rt.tick(DT)
        ticks.append(sink.shown[-1] if len(sink.shown) > n else None)
    runs.append({"name": "stripes-static", "effect": {"stripes": [[10, 20, 30], [200, 100, 0]]},
                 "device": {"segments": 7, "brightness": 1.0, "tau": 0.1, "curve": "codes", "floor": 0.0,
                            "warmup_s": 1.0}, "dt": DT, "ticks": len(ticks), "sent": ticks})
    out["clock"] = runs
    # ALP parse
    def dg(m):
        return json.dumps(m)
    good = {"alp": 1, "src": "a", "seq": 1, "t": 5, "hz": 10, "edges": {"l": [[1, 2, 3]]}}
    datagrams = [dg(good), dg({**good, "t": None}), dg({k: v for k, v in good.items() if k != "t"}),
                 dg({"alp": 1, "src": "a", "seq": 2, "t": 0, "stop": True}), dg({**good, "alp": 2}),
                 dg({**good, "hz": 0}), dg({**good, "hz": 121}), dg({**good, "src": ""}), dg({**good, "seq": True}),
                 dg({**good, "edges": {"l": [[256, 0, 0]]}}), dg({**good, "edges": {"l": [[1.5, 0, 0]]}}),
                 dg({**good, "edges": {"l": []}}), dg({**good, "edges": {}}), dg({**good, "edges": {"t": [[1, 2, 3]]}}),
                 dg({**good, "edges": {"l": [[1, 2, 3]] * 65}}), dg({**good, "extra": {"x": 1}}), "[]", "junk",
                 dg({**good, "edges": {"l": [[9, 9, 9]] * 64, "r": [[9, 9, 9]] * 64, "t": [[9, 9, 9]] * 64,
                                       "b": [[9, 9, 9]] * 64}, "pad": "x" * 2000}),
                 dg({**good, "pad": "x" * 8200})]
    out["alp_parse"] = []
    for g in datagrams:
        p = alp.parse(g.encode())
        kind = None if p is None else ("stop" if isinstance(p, alp.Stop) else "frame")
        out["alp_parse"].append({"datagram": g, "bytes": len(g.encode()), "result": kind})
    # ALP receiver timeline
    def frame(seq, src="a", col=(255, 0, 0)):
        return dg({"alp": 1, "src": src, "seq": seq, "t": 0, "hz": 10, "edges": {"l": [list(col)]}})

    def stop(seq, src="a"):
        return dg({"alp": 1, "src": src, "seq": seq, "t": 0, "stop": True})
    events = [("feed", frame(5), 0.0), ("current", None, 0.1), ("feed", frame(4, col=(0, 0, 255)), 0.2),
              ("current", None, 0.2), ("feed", stop(6), 0.3), ("current", None, 0.3), ("feed", frame(1), 0.4),
              ("current", None, 0.4), ("current", None, 1.399), ("current", None, 1.41), ("feed", frame(0), 1.5),
              ("current", None, 1.5), ("feed", frame(1, "b", (0, 255, 0)), 1.6), ("feed", frame(1), 1.7),
              ("current", None, 1.7), ("feed", frame(2, "b"), 1.8), ("feed", stop(2), 1.9), ("current", None, 1.9),
              ("current", None, 3.0)]
    rx = alp.Receiver(clock=lambda: 0.0)
    timeline = []
    for kind, data, now in events:
        if kind == "feed":
            rx.feed(data.encode(), "192.0.2.1", now=now)
            timeline.append({"op": "feed", "datagram": data, "now": now})
        else:
            f = rx.current(now)
            timeline.append({"op": "current", "now": now,
                             "expect": None if f is None else {"src": f.src, "seq": f.seq,
                                                               "l": [list(c) for c in f.edges["l"]]}})
    out["alp_receiver"] = {"timeline": timeline,
                           "stale": {k: s_.stale for k, s_ in rx.senders.items()}}
    return out


GENERATORS = {"mapping": mapping, "calibration": calibration, "ambient": ambient,
              "step_response": step_response, "session": session}


def dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), allow_nan=False) + "\n"


def close(a, b, tol=1e-9, path="$"):
    """Structural comparison: floats within tol, everything else equal. Returns the first mismatch or None."""
    if isinstance(a, float) or isinstance(b, float):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) \
                and math.isfinite(a) and abs(a - b) <= tol:
            return None
        return f"{path}: {a!r} != {b!r}"
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            return f"{path}: keys {sorted(a)} != {sorted(b)}"
        for k in a:
            if (m := close(a[k], b[k], tol, f"{path}.{k}")):
                return m
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{path}: length {len(a)} != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            if (m := close(x, y, tol, f"{path}[{i}]")):
                return m
        return None
    return None if a == b else f"{path}: {a!r} != {b!r}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--reference", type=Path, help="reference tree (the directory containing server/ and tools/)")
    g.add_argument("--daemon", action="store_true")
    ap.add_argument("--check", action="store_true", help="compare with the committed vectors instead of writing")
    ap.add_argument("--out", type=Path, default=HERE)
    a = ap.parse_args(argv)
    impl = reference_impl(a.reference) if a.reference else daemon_impl()
    bad = 0
    for suite in SUITES:
        data = json.loads(dumps(GENERATORS[suite](impl)))
        path = a.out / f"{suite}.json"
        if a.check:
            ref = json.loads(path.read_text())
            data["generated_by"] = ref["generated_by"]
            m = close(ref, data)
            print(f"{suite}: {'ok' if m is None else 'MISMATCH ' + m}")
            bad += m is not None
        else:
            path.write_text(dumps(data))
            print(f"{suite}: {path.stat().st_size // 1024} KiB")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

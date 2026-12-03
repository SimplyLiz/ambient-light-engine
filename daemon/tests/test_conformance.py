"""The daemon reproduces the golden vectors in conformance/*.json (generated from the reference).

Written as an independent consumer of the vectors: inputs are read from the JSON only, the way a
second implementation (e.g. Kotlin) would use them. Floats within 1e-9, bytes exact.
"""
import json
import unittest
from pathlib import Path

from ambientlightengine.effects.ambient import PROFILES, Ambient, Tuning, at, at_linear, resample
from ambientlightengine.effects.stripes import Stripes
from ambientlightengine.engine import Device, Runtime, parse_curve, parse_floor, parse_tau, points, transfer
from ambientlightengine.sources.alp import Frame, Receiver, Stop, parse
from ambientlightengine.tools import step_response as sr

DIR = Path(__file__).resolve().parent.parent.parent / "conformance"
TOL = 1e-9


def load(suite):
    data = json.loads((DIR / f"{suite}.json").read_text())
    assert data["format"] == "ambientlightengine-conformance" and data["version"] == 1
    assert data["generated_by"] == "reference", data["generated_by"]
    return data


class Sink:
    def __init__(self, warmup=0.0):
        self.warmup, self.shown = warmup, []

    def start(self):
        pass

    def stop(self):
        pass

    def show(self, rgb):
        self.shown.append(list(rgb))
        return True


class Src:
    frame = None

    def current(self, now=None):
        return self.frame


def to_frame(f):
    return None if f is None else Frame(f["src"], f["seq"], float(f["hz"]),
                                        {k: [tuple(c) for c in v] for k, v in f["edges"].items()})


class ConformanceTest(unittest.TestCase):
    def assertClose(self, got, want, msg=None):
        if isinstance(want, list):
            self.assertEqual(len(got), len(want), msg)
            for g, w in zip(got, want):
                self.assertClose(g, w, msg)
        elif want is None:
            self.assertIsNone(got, msg)
        else:
            self.assertLessEqual(abs(got - want), TOL, msg)

    def test_mapping(self):
        v = load("mapping")
        for t in v["transfer"]:
            self.assertClose([transfer(t["curve"])(c / 255) for c in t["codes"]], t["drive"], t["curve"])
        fns = {"curve": parse_curve, "floor": parse_floor, "tau": parse_tau}
        for case in v["parse"]:
            if case.get("error"):
                with self.assertRaises(ValueError, msg=case):
                    fns[case["key"]](case["input"])
            else:
                self.assertEqual(fns[case["key"]](case["input"]), case["value"], case)
        for case in v["points"]:
            self.assertClose([list(p) for p in points(case["n"], case["placement"])], case["points"])
        for i, case in enumerate(v["device"]):
            c = case["device"]
            d = Device(Sink(), points(c["segments"], None), brightness=c["brightness"], tau=c["tau"], gain=c["gain"])
            d.curve, d.floor, d.calibrate = c["curve"], c["floor"], c["calibrate"]
            for k, s in enumerate(case["steps"]):
                self.assertEqual(d.map([tuple(x) for x in s["colors"]], s["dt"]), s["out"], (i, k))
        for case in v["edge"]:
            f = case["fields"]
            self.assertClose([list(at(f, y)) for y in case["y"]], case["at"])
            self.assertClose([list(at_linear(f, y)) for y in case["y"]], case["at_linear"])
            self.assertClose(resample(f, 7), case["resample7"])

    def test_calibration(self):
        v = load("calibration")
        self.assertEqual({k: v["reference_calibration"][k] for k in ("curve", "floor", "tau")},
                         {"curve": 1.4, "floor": 0.04, "tau": 0.1})
        for t in v["steady"]:
            for code, want in zip(t["codes"], t["out"]):
                d = Device(Sink(), [(0.0, 0.5)], brightness=t["brightness"], tau=t["tau"], gain=t["gain"])
                d.curve, d.floor = t["curve"], t["floor"]
                c = code / 255
                for _ in range(t["steps"]):
                    raw = d.map([(c, c, c)], t["dt"])
                self.assertEqual(raw, want, (t["curve"], t["floor"], code))

    def test_ambient(self):
        v = load("ambient")
        pts = [tuple(p) for p in v["points"]]
        self.assertEqual([p["profile"] for p in v["profiles"]], list(PROFILES))
        for prof in v["profiles"]:
            tu = Tuning().set(prof["profile"])
            self.assertEqual(tu.dict(), prof["tuning"])
            src = Src()
            fx = Ambient(src, tu)
            for k, f in enumerate(v["frames"]):
                src.frame = to_frame(f)
                fx.advance(v["dt"])
                self.assertClose([list(c) for c in fx.sample(pts)], prof["samples"][k], (prof["profile"], k))
                self.assertClose(fx.scene, prof["scene"][k])
                self.assertClose(fx.gain, prof["gain"][k])

    def test_step_response(self):
        v = load("step_response")
        self.assertEqual((v["setup"]["fps"], v["setup"]["alp_hz"]), (sr.FPS, sr.ALP_HZ))
        for case in v["cases"]:
            tr, ch, shown, n = sr.run(case["curve"], case["tau"], tuple(case["from"]), tuple(case["to"]), case["floor"])
            label = (case["config"], case["step"])
            self.assertEqual(ch, case["channel"], label)
            keep = [i for i, (t, _) in enumerate(tr["alp"]) if t > -0.1 - 1e-9]
            self.assertClose([tr["alp"][i][0] for i in keep], case["t"], label)
            for stage, want in case["trace"].items():
                self.assertClose([tr[stage][i][1] for i in keep], want, label + (stage,))
            self.assertEqual(shown, case["frames_after_step"], label)
            self.assertEqual((len(shown), n), (case["sent_after_step"], case["ticks_after_step"]), label)
            for stage, cr in case["crossings_ms"].items():
                got = sr.crossings(tr[stage])
                self.assertEqual({str(p): list(x) if x else None for p, x in got.items()}, cr, label + (stage,))

    def test_session_timing(self):
        v = load("session")
        for run in v["clock"]:
            rt = Runtime(v["constants"]["fps"])
            dv = run["device"]
            sink = Sink(warmup=dv["warmup_s"])
            d = Device(sink, points(dv["segments"], None), brightness=dv["brightness"], tau=dv["tau"])
            d.curve, d.floor = dv["curve"], dv["floor"]
            rt.play("x", Stripes(run["effect"]["stripes"]), {"lamp": d})
            for k, want in enumerate(run["sent"]):
                n = len(sink.shown)
                rt.tick(run["dt"])
                self.assertEqual(sink.shown[-1] if len(sink.shown) > n else None, want, (run["name"], k))
        for case in v["alp_parse"]:
            p = parse(case["datagram"].encode())
            kind = None if p is None else ("stop" if isinstance(p, Stop) else "frame")
            self.assertEqual(kind, case["result"], case["datagram"][:80])
        rx = Receiver(clock=lambda: 0.0)
        for ev in v["alp_receiver"]["timeline"]:
            if ev["op"] == "feed":
                rx.feed(ev["datagram"].encode(), "192.0.2.1", now=ev["now"])
            else:
                f = rx.current(ev["now"])
                got = None if f is None else {"src": f.src, "seq": f.seq, "l": [list(c) for c in f.edges["l"]]}
                self.assertEqual(got, ev["expect"], ev)
        self.assertEqual({k: s.stale for k, s in rx.senders.items()}, v["alp_receiver"]["stale"])


if __name__ == "__main__":
    unittest.main()

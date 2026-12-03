"""Ambient quality stages and profiles, telemetry, calibration (ported from the reference
test_ambient_quality.py; the per-lamp/resume parts that used Patterns are in test_session.py)."""
import math
import random
import unittest
from dataclasses import fields

from ambientlightengine.effects import Ambient
from ambientlightengine.effects.ambient import (PROFILES, SLEW, Tuning, accentuate, adapt_gain, at, at_linear,
                                         black_level)
from ambientlightengine.engine import Device, Runtime, column
from ambientlightengine.engine.mapper import parse_curve, parse_floor, transfer
from ambientlightengine.sources import Receiver
from tests.test_ambient import BLACK, RED, WHITE, FakeClock, frame, run
from tests.test_light import FakeBackend

FPS = 20
TUNABLE = [f.name for f in fields(Tuning) if f.name != "name"]


def setup(tuning=None):
    clock = FakeClock()
    rx = Receiver(clock=clock)
    return clock, rx, Ambient(rx, tuning)


def feed_run(rx, clock, fx, colors_by_frame, side="l"):
    """One frame per entry (10 Hz), two engine frames in between; returns all samples."""
    pts = column(7, -1.0 if side == "l" else 1.0)
    out = []
    for i, cols in enumerate(colors_by_frame):
        rx.feed(frame(i + 1, l=cols, r=cols), now=clock.t)
        for _ in range(2):
            clock.t += 1 / FPS
            fx.advance(1 / FPS)
            out.append(fx.sample(pts))
    return out


class TuningTest(unittest.TestCase):
    def test_baseline_is_default(self):
        self.assertEqual(Tuning(), PROFILES["baseline"])
        self.assertFalse(Tuning().processing())

    def test_set_profile_and_override(self):
        t = Tuning().set("cinema")
        self.assertEqual(t.name, "cinema")
        self.assertTrue(t.linear)
        t.set(linear=False)
        self.assertEqual(t.name, "cinema*")
        self.assertFalse(t.linear)
        self.assertTrue(PROFILES["cinema"].linear, "the profile itself stays unchanged")

    def test_set_rejects_and_clamps(self):
        with self.assertRaises(KeyError):
            Tuning().set("disco")
        with self.assertRaises(TypeError):
            Tuning().set(sparkle=1)
        t = Tuning().set(slew=50, accent=9, black=-1, level=0)
        self.assertEqual(t.slew, SLEW)
        self.assertEqual(t.accent, 0.5)
        self.assertEqual(t.black, 0.0)
        self.assertGreater(t.level, 0)

    def test_profiles_are_only_parameters(self):
        for name, p in PROFILES.items():
            self.assertIsInstance(p, Tuning)
            self.assertLessEqual(p.slew, SLEW, name)

    def test_no_profile_boosts_saturation(self):
        # decision 1.12.: no artificial saturation boost while colour fidelity is researched
        for name, p in PROFILES.items():
            self.assertEqual(p.accent, 0.0, name)


class StagesTest(unittest.TestCase):
    def test_black_level(self):
        self.assertEqual(black_level([0.005, 0.005, 0.005], 0.01), [0, 0, 0])
        c = [0.5, 0.4, 0.3]
        self.assertEqual(black_level(c, 0.01), c)
        mid = black_level([0.015] * 3, 0.01)            # soft between black and 2*black
        self.assertTrue(0 < mid[0] < 0.015)

    def test_accent_keeps_grey_and_range(self):
        self.assertEqual(accentuate([0.3, 0.3, 0.3], 0.5), [0.3, 0.3, 0.3])
        c = [0.6, 0.3, 0.1]
        a = accentuate(c, 0.35)
        self.assertGreater((max(a) - min(a)) / max(a), (max(c) - min(c)) / max(c))
        for col in ([1, 0, 0], [0.9, 0.85, 0.01], [0.02, 0.0, 0.9]):
            self.assertTrue(all(0 <= v <= 1 for v in accentuate(col, 0.5)))

    def test_adapt_never_lifts_dark(self):
        self.assertLessEqual(adapt_gain(0.005, 1.0), 1.0)
        self.assertLess(adapt_gain(0.8, 0.5), 1.0)
        self.assertGreater(adapt_gain(0.05, 0.5), 1.0)
        self.assertEqual(adapt_gain(0.3, 0.0), 1.0)
        self.assertLessEqual(adapt_gain(0.021, 1.0), 1.6)

    def test_linear_interpolation_is_brighter_in_between(self):
        fields_ = [[1, 0, 0], [0, 1, 0]]
        y = 0.5
        lin, srgb = at_linear(fields_, y), at(fields_, y)
        self.assertAlmostEqual(srgb[0], 0.5)
        self.assertAlmostEqual(lin[0], 0.735, places=3)      # half the light, no dark saddle
        for a, b in zip(at_linear(fields_, 0.25), fields_[0]):
            self.assertAlmostEqual(a, b)


class FlashLimitTest(unittest.TestCase):
    """No profile and no single stage may bypass the central swing limit (SLEW in sRGB)."""

    def assert_limited(self, tuning, label):
        clock, rx, fx = setup(tuning)
        seq = ([[WHITE] * 7] * 3 + [[BLACK] * 7] * 3 + [[RED] * 7] * 3) * 4
        out = feed_run(rx, clock, fx, seq)
        cap = min(tuning.slew, SLEW) / FPS + 1e-9
        for a, b in zip(out, out[1:]):
            d = max(abs(x - y) for ca, cb in zip(a, b) for x, y in zip(ca, cb))
            self.assertLessEqual(d, cap, label)

    def test_profiles(self):
        for name in PROFILES:
            self.assert_limited(Tuning().set(name), name)

    def test_single_stages(self):
        on = {"linear": True, "accent": 0.5, "adapt": 1.0, "black": 0.05, "smooth": True,
              "level": 0.3, "slew": 1.0, "calm": 2.0, "knee": 0.01}
        for k in TUNABLE:
            self.assert_limited(Tuning().set(**{k: on[k]}), k)


class SmoothTest(unittest.TestCase):
    def jitter(self, tuning):
        clock, rx, fx = setup(tuning)
        r = random.Random(7)
        seq = [[[128 + r.randint(-8, 8)] * 3] * 7 for _ in range(60)]
        out = feed_run(rx, clock, fx, seq)[40:]          # eingeschwungen
        return sum(abs(a[0][0] - b[0][0]) for a, b in zip(out, out[1:])) / len(out)

    def test_smooth_damps_noise(self):
        self.assertLess(self.jitter(Tuning().set(smooth=True)), 0.5 * self.jitter(Tuning()))

    def test_smooth_does_not_slow_scene_change(self):
        for t in (Tuning(), Tuning().set(smooth=True)):
            clock, rx, fx = setup(t)
            out = feed_run(rx, clock, fx, [[BLACK] * 7] * 3 + [[WHITE] * 7] * 6)
            self.assertGreater(out[-1][0][0], 0.95, t.name)   # almost at the top 0.6 s after the cut

    def test_live_switch_has_no_jump(self):
        tu = Tuning()
        clock, rx, fx = setup(tu)
        feed_run(rx, clock, fx, [[[200, 40, 10]] * 7] * 10)
        before = fx.sample(column(7, -1.0))
        tu.set("night")
        out = feed_run(rx, clock, fx, [[[200, 40, 10]] * 7])
        d = max(abs(x - y) for x, y in zip(before[0], out[0][0]))
        self.assertLessEqual(d, SLEW / FPS + 1e-9)


class TelemetryTest(unittest.TestCase):
    def test_rates_use_active_time(self):
        rt = Runtime(FPS)
        be = FakeBackend(warmup=1.0)
        rt.play("x", Ambient(Receiver(clock=lambda: 0.0)), {"a": Device(be, column(7))})
        for _ in range(3 * FPS):
            rt.tick(1 / FPS)
        st = rt.stats()
        d = st["devices"]["a"]
        self.assertAlmostEqual(st["ticking_s"], 3.0, places=2)
        self.assertAlmostEqual(st["fps_computed"], FPS, places=1)
        self.assertAlmostEqual(d["active_s"], 2.0, delta=0.06)       # without the 1 s warm-up
        self.assertEqual(d["rendered"], d["sent"] + d["unchanged"])
        self.assertIn("analysis", d)
        self.assertIsNone(d["displayed"])

    def test_receiver_rate(self):
        rx = Receiver(clock=lambda: 0.0)
        for i in range(21):
            rx.feed(frame(i + 1, l=[RED]), now=i * 0.1)
        s = rx.stats(now=2.0)["senders"]["app.test"]
        self.assertAlmostEqual(s["fps_received"], 10.0, places=1)
        self.assertAlmostEqual(s["live_s"], 2.0, places=2)

    def test_analysis_counts_new_frames_only(self):
        clock, rx, fx = setup()
        rx.feed(frame(1, l=[RED]), now=0)
        run(fx, clock, 0.5)                                # 10 engine frames, one ALP frame
        self.assertEqual(fx.stats()["analyzed"], 1)


class CalibrationTest(unittest.TestCase):
    def test_gain_and_switch(self):
        d = Device(FakeBackend(), column(1), brightness=1.0, tau=0.1, gain=(1.0, 0.5, 0.25))
        for _ in range(100):
            raw = d.map([(1.0, 1.0, 1.0)], 0.05)
        self.assertEqual(raw, [255, 127, 64])   # 127.5 rounds to even
        d.calibrate = False
        self.assertEqual(d.map([(1.0, 1.0, 1.0)], 0.05), [255, 255, 255])

    def test_gain_is_clamped(self):
        self.assertEqual(Device(FakeBackend(), column(1), gain=(2, -1, 0.5)).gain, [1.0, 0.0, 0.5])


class CurveTest(unittest.TestCase):
    """Lamp curve (Device.curve): codes is the old expression, srgb decodes the code."""

    @staticmethod
    def settle(curve, code, brightness=1.0, gain=(1.0, 1.0, 1.0)):
        d = Device(FakeBackend(), column(1), brightness=brightness, tau=0.1, gain=gain)
        d.curve = curve
        for _ in range(400):
            raw = d.map([(code, code, code)], 0.05)
        return raw

    def test_codes_is_bit_identical_to_before(self):
        rnd = random.Random(7)
        for gamma in (1.0, 1.3):
            for curve in ("codes", parse_curve(1), parse_curve("1.0")):
                gain = [rnd.random() for _ in range(3)]
                b = rnd.random()
                d = Device(FakeBackend(), column(7), brightness=b, tau=0.15, gamma=gamma, gain=gain)
                d.curve = curve
                out = [[0.0] * 3 for _ in range(7)]
                for _ in range(300):
                    dt = rnd.choice((0.02, 0.05, 0.1))
                    cols = [tuple(rnd.uniform(-0.1, 1.1) for _ in range(3)) for _ in range(7)]
                    k = math.exp(-dt / 0.15)
                    ref = []
                    for o, c in zip(out, cols):          # the expression before curve, verbatim
                        for j in range(3):
                            o[j] += (max(0.0, min(1.0, c[j])) - o[j]) * (1 - k)
                            ref.append(round(255 * (o[j] * gain[j] * b) ** (1 / gamma)))
                    self.assertEqual(d.map(cols, dt), ref)

    def test_srgb_decodes_dark_codes(self):
        self.assertAlmostEqual(transfer("srgb")(20 / 255) * 255, 1.78, places=2)   # ~0.7 % of 255
        self.assertAlmostEqual(transfer("srgb")(80 / 255) * 255, 20.46, places=2)   # ~11.5x instead of 4x
        self.assertEqual(self.settle("srgb", 20 / 255), [2, 2, 2])
        self.assertEqual(self.settle("srgb", 80 / 255), [20, 20, 20])
        self.assertEqual(self.settle("codes", 20 / 255), [20, 20, 20])
        self.assertEqual(self.settle("srgb", 1.0), [255, 255, 255])

    def test_brightness_and_gain_scale_light_after_decode(self):
        # 255 · T(code) · gain · Helligkeit: white at brightness 0.5 is half the light, not 0.5**2.2
        self.assertEqual(self.settle("srgb", 1.0, brightness=0.5, gain=(1.0, 0.5, 0.25)), [128, 64, 32])

    def test_near_black_is_off(self):
        self.assertEqual(self.settle("srgb", 5 / 255, brightness=0.5), [0, 0, 0])
        self.assertEqual(self.settle(2.2, 0.0), [0, 0, 0])

    def test_monotonic_and_endpoints(self):
        for curve in ("codes", "srgb", 1.6, 2.2):
            t = transfer(curve) if curve != "codes" else (lambda c: c)
            drive = [t(i / 255) for i in range(256)]
            self.assertTrue(all(a <= b for a, b in zip(drive, drive[1:])), curve)
            self.assertEqual((drive[0], drive[-1]), (0.0, 1.0))
        # in between: an exponent between codes and srgb
        c = 0.3
        self.assertLess(transfer(2.2)(c), transfer(1.6)(c))
        self.assertLess(transfer(1.6)(c), c)

    def test_parse(self):
        self.assertEqual(parse_curve("SRGB"), "srgb")
        self.assertEqual(parse_curve(" codes "), "codes")
        self.assertEqual(parse_curve(1), "codes")
        self.assertEqual(parse_curve("2.2"), 2.2)
        for bad in ("gamma", 0, -1, 5, None, True, [2]):
            with self.assertRaises(ValueError, msg=bad):
                parse_curve(bad)


class FloorTest(unittest.TestCase):
    """Floor (Device.floor): dimmed white at black, 0 is the old expression."""

    @staticmethod
    def settle(color, floor, curve="codes", brightness=0.5, gain=(1.0, 1.0, 1.0)):
        d = Device(FakeBackend(), column(1), brightness=brightness, tau=0.1, gain=gain)
        d.curve, d.floor = curve, floor
        for _ in range(400):
            raw = d.map([color], 0.05)
        return raw

    def test_black_stays_dim_white(self):
        for curve in ("codes", "srgb", 2.2):
            self.assertEqual(self.settle((0, 0, 0), 0.0, curve), [0, 0, 0])
            self.assertEqual(self.settle((0, 0, 0), 0.06, curve), [8, 8, 8], curve)   # 255·0.06·0.5

    def test_colors_above_floor_untouched_dark_ones_filled(self):
        red = (0.5, 0.1, 0.05)                              # T(0.5) = 0.5 ≥ floor
        self.assertEqual(self.settle(red, 0.1), self.settle(red, 0.0))
        dim = (0.04, 0.0, 0.0)                              # codes: max 0.04 < 0.1 → + 0.06 white
        self.assertEqual(self.settle(dim, 0.1, brightness=1.0), [26, 15, 15])

    def test_white_unchanged_and_gain_applies(self):
        self.assertEqual(self.settle((1, 1, 1), 0.1), self.settle((1, 1, 1), 0.0))
        self.assertEqual(self.settle((0, 0, 0), 0.1, brightness=1.0, gain=(1.0, 0.8, 0.5)), [26, 20, 13])

    def test_zero_is_bit_identical(self):
        rnd = random.Random(3)
        for _ in range(50):
            c = (rnd.random(), rnd.random(), rnd.random())
            d0 = Device(FakeBackend(), column(1), brightness=0.7, tau=0.1)
            d1 = Device(FakeBackend(), column(1), brightness=0.7, tau=0.1)
            d1.floor = 0.0
            self.assertEqual(d0.map([c], 0.05), d1.map([c], 0.05))

    def test_parse(self):
        self.assertEqual(parse_floor("0.06"), 0.06)
        self.assertEqual(parse_floor(0), 0.0)
        for bad in (-0.1, 0.6, "x", None, True):
            with self.assertRaises(ValueError, msg=bad):
                parse_floor(bad)


if __name__ == "__main__":
    unittest.main()

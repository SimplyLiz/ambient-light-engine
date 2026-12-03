"""Hard limits the engine keeps (README "Rules"): slew <= 2 per second, tau >= 0.1 s, no gamma before
slew, no saturation boost. Each one is enforced in code, not only by convention."""
import random
import unittest

from ambientlightengine.config import ConfigError, parse
from ambientlightengine.effects import PROFILES, Ambient, Tuning
from ambientlightengine.effects.ambient import SLEW
from ambientlightengine.engine import MIN_TAU, Device, column, parse_tau, tone
from ambientlightengine.sources import ProceduralSource
from tests.test_light import FakeBackend

DT = 0.05


def drive(tuning, frames, fields=7):
    """frames: list of RGB 0..255 per 100 ms; returns Ambient samples per 50 ms tick (left lamp)."""
    src = ProceduralSource()
    fx = Ambient(src, tuning)
    out = []
    for c in frames:
        src.send(c, fields=fields)
        for _ in range(2):
            fx.advance(DT)
            out.append(fx.sample(column(7, -1.0)))
    return out


class SlewTest(unittest.TestCase):
    def test_constant_and_clamp(self):
        self.assertEqual(SLEW, 2.0)
        self.assertEqual(Tuning().set(slew=50).slew, SLEW)
        for name, p in PROFILES.items():
            self.assertLessEqual(p.slew, SLEW, name)

    def test_random_content_never_faster_than_slew(self):
        r = random.Random(11)
        frames = [tuple(r.choice((0, 255)) for _ in range(3)) for _ in range(60)]
        for name in PROFILES:
            out = drive(Tuning().set(name), frames)
            for a, b in zip(out, out[1:]):
                d = max(abs(x - y) for ca, cb in zip(a, b) for x, y in zip(ca, cb))
                self.assertLessEqual(d, SLEW * DT + 1e-9, name)

    def test_smoothed_code_stays_within_slew(self):
        """The EMA after the slew can only be slower: Device.out never moves more than SLEW*dt per tick."""
        r = random.Random(5)
        frames = [(r.choice((0, 255)),) * 3 for _ in range(40)]
        d = Device(FakeBackend(), column(7), tau=MIN_TAU)
        prev = [o[:] for o in d.out]
        for colors in drive(Tuning(), frames):
            d.map(colors, DT)
            step = max(abs(x - y) for a, b in zip(prev, d.out) for x, y in zip(a, b))
            self.assertLessEqual(step, SLEW * DT + 1e-9)
            prev = [o[:] for o in d.out]


class TauTest(unittest.TestCase):
    def test_device_clamps(self):
        self.assertEqual(Device(FakeBackend(), column(1), tau=0.0).tau, MIN_TAU)

    def test_parse_rejects(self):
        self.assertEqual(MIN_TAU, 0.1)
        with self.assertRaises(ValueError):
            parse_tau(0.09)

    def test_config_falls_back_never_below(self):
        c = parse({"devices": [{"id": "a", "driver": "govee", "host": "192.0.2.1",
                                "calibration": {"tau": 0.05}}]})
        self.assertEqual(tone("a", c.devices[0].placement)["tau"], 0.18)


class GammaTest(unittest.TestCase):
    def test_temporal_step_is_linear_in_srgb_codes(self):
        """Black -> code 128 with linear interpolation on: the step after one tick is exactly SLEW*dt
        in the sRGB code domain. A transfer before the slew would change that value."""
        for tu in (Tuning(), Tuning().set(linear=True), Tuning().set(linear=True, smooth=True, calm=0.0)):
            src = ProceduralSource()
            fx = Ambient(src, tu)
            src.send((0, 0, 0))
            for _ in range(60):
                fx.advance(DT)
            src.send((128, 128, 128))
            fx.advance(DT)
            self.assertAlmostEqual(fx.sample([(-1.0, 0.5)])[0][0], SLEW * DT, places=12, msg=tu.name)

    def test_curve_acts_after_smoothing(self):
        """The smoothing state stays in codes whatever the curve: the curve sits after slew and EMA."""
        a, b = Device(FakeBackend(), column(1), tau=0.13), Device(FakeBackend(), column(1), tau=0.13)
        b.curve = 2.2
        for c in (0.2, 0.9, 0.5, 0.5, 0.1):
            a.map([(c, c, c)], DT)
            b.map([(c, c, c)], DT)
            self.assertEqual(a.out, b.out)

    def test_engine_never_sets_gamma(self):
        with self.assertRaises(ConfigError):
            parse({"devices": [{"id": "a", "driver": "govee", "host": "192.0.2.1", "calibration": {"gamma": 2.2}}]})
        self.assertEqual(Device(FakeBackend(), column(1)).gamma, 1.0)


class SaturationTest(unittest.TestCase):
    def test_no_profile_or_default_boosts(self):
        self.assertEqual(Tuning().accent, 0.0)
        for name, p in PROFILES.items():
            self.assertEqual(p.accent, 0.0, name)

    def test_colours_pass_unchanged(self):
        """Baseline: a settled colour comes out exactly as it went in (no saturation, no hue change)."""
        for c in ((200, 40, 10), (30, 200, 120), (90, 90, 250)):
            out = drive(Tuning(), [c] * 20)[-1][3]
            for got, want in zip(out, c):
                self.assertAlmostEqual(got, want / 255, places=12)


if __name__ == "__main__":
    unittest.main()

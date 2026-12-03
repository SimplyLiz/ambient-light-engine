"""Calibration plan (ambientlightengine.tools.calibrate): slow light, nothing sent without approval. No network.
Ported from the reference test_govee_calibration.py."""
import unittest
from unittest import mock

from ambientlightengine.tools import calibrate as cal


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.steps = cal.plan()

    def test_every_step_holds_and_has_n_colours(self):
        for s in self.steps:
            self.assertGreaterEqual(s.hold, cal.MIN_HOLD, s.id)
            self.assertEqual(len(s.colors), cal.N, s.id)
            self.assertTrue(all(0 <= v <= 255 for c in s.colors for v in c), s.id)

    def test_ramps_respect_rate_limit(self):
        prev = cal.uni((0, 0, 0))
        for s in self.steps + [cal.Step("end", cal.uni(cal.END))]:
            fr = [prev] + list(cal.frames(prev, s.colors))
            self.assertEqual(fr[-1], s.colors, s.id)
            self.assertGreaterEqual(len(fr) - 1, cal.MIN_RAMP * cal.FPS, s.id)
            for a, b in zip(fr, fr[1:]):
                step = max(abs(x - y) for ca, cb in zip(a, b) for x, y in zip(ca, cb))
                self.assertLessEqual(step, cal.MAX_RATE / cal.FPS + 1, s.id)   # +1: rounding
            prev = s.colors

    def test_rate_far_below_engine_slew(self):
        from ambientlightengine.effects.ambient import SLEW
        self.assertLessEqual(cal.MAX_RATE / 255, SLEW / 4)


class GuardTest(unittest.TestCase):
    def test_run_refuses_without_approval_and_sends_nothing(self):
        with mock.patch.object(cal.GoveeRazer, "_send") as send, mock.patch.object(cal, "run") as run:
            self.assertEqual(cal.main(["run", "192.0.2.1"]), 2)
        send.assert_not_called()
        run.assert_not_called()

    def test_plan_sends_nothing(self):
        with mock.patch.object(cal.GoveeRazer, "_send") as send, mock.patch("builtins.print"):
            self.assertEqual(cal.main(["plan", "C"]), 0)
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()

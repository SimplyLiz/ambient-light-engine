"""Step response (reference a296d40): the table measured offline on the reference must come out of the
daemon unchanged. Values in ms, linearly interpolated between ticks (docs/spec/engine.md)."""
import unittest

from ambientlightengine.tools import step_response as sr

K, W = sr.K, sr.W

# config -> stage -> (rising t10/t50/t90, falling t10/t50/t90), from the reference table
TABLE = {
    "A": {"slew": ((50, 250, 450), (50, 250, 450)), "ema": ((129, 388, 694), (129, 388, 694)),
          "rgb8": ((255, 475, 781), (93, 295, 513))},
    "B": {"rgb8": ((155, 397, 702), (128, 379, 647))},
    "C": {"ema": ((98, 324, 544), (98, 324, 544)), "rgb8": ((205, 405, 594), (67, 239, 438))},
    "D": {"ema": ((111, 349, 596), (111, 349, 596)), "rgb8": ((224, 432, 658), (78, 262, 466))},
}
FIRST_DRIVE = {"A": (200, 650), "B": (100, 850), "C": (150, 550), "D": (150, 550)}   # >=5 % up, <=5 % down
GREY = {"A": {"slew": (13, 63, 125), "rgb8": (59, 191, 507)}, "C": {"rgb8": (41, 130, 307)}}


def interp(tr):
    c = sr.crossings(tr)
    return tuple(c[p][1] for p in (10, 50, 90))


class StepResponseTest(unittest.TestCase):
    def test_reference_table(self):
        for cfg, stages in TABLE.items():
            curve, tau = sr.CONFIGS[cfg]
            for step, idx in (("black-white", 0), ("white-black", 1), ("black-red", 0), ("red-black", 1)):
                tr, _, _, _ = sr.run(curve, tau, *sr.STEPS[step])
                for stage, expect in stages.items():
                    self.assertEqual(interp(tr[stage]), expect[idx], (cfg, step, stage))

    def test_first_visible_drive(self):
        for cfg, (up, down) in FIRST_DRIVE.items():
            curve, tau = sr.CONFIGS[cfg]
            tr, _, _, _ = sr.run(curve, tau, K, W)
            self.assertEqual(sr.first_drive(tr["rgb8"], 0.05, True), up, cfg)
            tr, _, _, _ = sr.run(curve, tau, W, K)
            self.assertEqual(sr.first_drive(tr["rgb8"], 0.05, False), down, cfg)

    def test_grey_steps(self):
        for cfg, stages in GREY.items():
            tr, _, _, _ = sr.run(*sr.CONFIGS[cfg], *sr.STEPS["grey25-50"])
            for stage, expect in stages.items():
                self.assertEqual(interp(tr[stage]), expect, (cfg, stage))

    def test_packet_rate_after_step(self):
        """25 of 40 ticks sent after a full step (A), then quiet: dedupe, not keepalive."""
        _, _, shown, n = sr.run(*sr.CONFIGS["A"], K, W)
        self.assertEqual((len(shown), n), (25, 40))

    def test_slew_carries_full_step_in_450ms(self):
        for cfg in sr.CONFIGS:
            tr, _, _, _ = sr.run(*sr.CONFIGS[cfg], K, W)
            self.assertEqual(interp(tr["slew"]), (50, 250, 450), cfg)

    def test_reference_calibration_is_faster_than_a(self):
        """Accepted calibration (curve 1.4, floor 0.04, tau 0.10): full rise t90 below config A."""
        _, curve, tau, floor = sr.REFERENCE
        tr, _, _, _ = sr.run(curve, tau, K, W, floor)
        self.assertEqual(interp(tr["rgb8"]), (184, 388, 583))
        self.assertLess(interp(tr["rgb8"])[2], TABLE["A"]["rgb8"][0][2])


if __name__ == "__main__":
    unittest.main()

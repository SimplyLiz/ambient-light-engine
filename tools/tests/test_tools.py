"""Offline smoke tests for the measurement tools (no network, no lamps). Run: python -m unittest discover tools/tests"""
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AlpSequenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seq = load("alp_sequence")

    def test_frames_are_valid_alp_and_deterministic(self):
        from ambientlightengine.sources.alp import Frame, parse
        a = list(self.seq.frames())
        b = list(self.seq.frames())
        self.assertEqual(a, b)
        self.assertEqual(len(a), int(self.seq.DURATION * self.seq.HZ))
        for t, name, edges in a[::25]:
            msg = {"alp": 1, "src": "seq", "seq": 1, "hz": self.seq.HZ, "edges": edges}
            self.assertIsInstance(parse(json.dumps(msg).encode()), Frame, name)

    def test_measure_is_deterministic_and_within_engine_limit(self):
        r1 = self.seq.measure("baseline", {})
        r2 = self.seq.measure("baseline", {})
        self.assertEqual(r1, r2)
        self.assertIn("grey+noise", r1)
        for name, m in r1.items():
            self.assertLessEqual(m["max_hub_s"], 2.1, name)     # slew limit of the engine

    def test_cli_measure_runs(self):
        out = subprocess.run([sys.executable, str(TOOLS / "alp_sequence.py"), "measure"],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("jitter", out.stdout)


class GoveeRazerTest(unittest.TestCase):
    def test_headers_and_rainbow(self):
        g = load("govee_razer")
        self.assertEqual(g.header("stretch", 7), [0xBB, 0, 0x20, 0xB0, 1, 7])
        self.assertEqual(g.header("dynseg", 7)[:3], [0xBB, 0, 23])
        self.assertEqual(len(g.rainbow(7)), 21)


if __name__ == "__main__":
    unittest.main()

"""Config loading and validation; the shipped example contains placeholders only."""
import re
import unittest
from pathlib import Path

from ambientlightengine.config import ConfigError, load, parse
from ambientlightengine.engine import REFERENCE_CALIBRATION, tone

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "config.example.yaml"


def dev(**kw):
    d = {"id": "a", "driver": "govee", "host": "192.0.2.1"}
    d.update(kw)
    return {"devices": [d]}


class ConfigTest(unittest.TestCase):
    def test_example_loads(self):
        c = load(EXAMPLE)
        self.assertEqual([d.id for d in c.devices], ["left", "right", "shelf"])
        left = c.devices[0]
        self.assertEqual((left.driver, left.model, left.placement["side"]), ("govee", "H6076", "l"))
        self.assertEqual(tone("left", left.placement), REFERENCE_CALIBRATION)
        self.assertEqual((c.devices[2].protocol, c.devices[2].leds), ("ddp", 60))
        self.assertIn("warm-cold", c.stripes)
        self.assertEqual(c.path(c.state_file), EXAMPLE.parent / "state" / "state.json")

    def test_example_has_placeholders_only(self):
        text = EXAMPLE.read_text()
        for ip in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
            self.assertTrue(ip.startswith("192.0.2.") or ip in ("127.0.0.1", "0.0.0.0"), ip)
        self.assertNotRegex(text, r"\.lan\b")
        self.assertNotRegex(text, r"\blight\.[a-z_]+")
        self.assertNotRegex(text, r"media_player\.")

    def test_defaults(self):
        c = parse(dev())
        self.assertEqual((c.control_host, c.control_port, c.alp_port, c.fps), ("127.0.0.1", 8130, 8131, 20))
        self.assertEqual(c.devices[0].model, "H6076")
        self.assertEqual(c.alp_senders, [])

    def test_errors(self):
        bad = [dev(id="Bad Id"), dev(driver="hue"), dev(host=""), dev(model="H9999"),
               dev(placement={"side": "x"}), dev(placement={"gain": [1, 1]}),
               dev(calibration={"gamma": 2}), dev(driver="wled"), dev(driver="wled", leds=10, protocol="artnet"),
               {"devices": [{"id": "a", "driver": "govee", "host": "h"}, {"id": "a", "driver": "govee", "host": "h"}]},
               {"devices": {}}, {"fps": 500}, {"alp": {"profile": "disco"}}, {"effects": {"stripes": {"x": [[1, 2]]}}},
               {"effects": {"stripes": {"fire": [[1, 2, 3]]}}}, []]
        for raw in bad:
            with self.assertRaises(ConfigError, msg=raw):
                parse(raw)

    def test_h607c_accepted(self):
        self.assertEqual(parse(dev(model="h607c")).devices[0].model, "H607C")

    def test_token_from_env(self):
        import os
        os.environ["AMBIENTLIGHTENGINE_TOKEN"] = "t0k"
        try:
            self.assertEqual(parse({}).control_token, "t0k")
        finally:
            del os.environ["AMBIENTLIGHTENGINE_TOKEN"]


if __name__ == "__main__":
    unittest.main()

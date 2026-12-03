"""Session manager: the reference's Patterns tests (fake Home Assistant) ported to drivers that take
the lamp themselves, plus per-lamp calibration, resume from the state file, and the Govee command
sequence for take/release. No network: fake drivers and a fake socket."""
import asyncio
import base64
import json
import tempfile
import time
import unittest
from pathlib import Path

import ambientlightengine.drivers.govee as govee
from ambientlightengine.drivers.base import Capabilities, DeviceState, Driver
from ambientlightengine.effects import AMBIENT, FIRE, Tuning, registry
from ambientlightengine.session import DeviceSpec, SessionManager
from ambientlightengine.sources import Receiver
from tests.test_light import FakeSock

PRIDE = "pride"


class FakeDriver(Driver):
    def __init__(self, segments=7, status=True):
        self.segments, self.has_status = segments, status
        self.log, self.frames = [], []
        self.state = DeviceState(on=True, brightness=40, rgb=(1, 2, 3), kelvin=0)
        self.fail = False

    @property
    def caps(self):
        return Capabilities("fake", self.segments, 30.0, status=self.has_status)

    def start(self):
        self.log.append("start")

    def stop(self):
        self.log.append("stop")

    def show(self, rgb):
        self.frames.append(list(rgb))
        return True

    async def prepare(self):
        self.log.append("prepare")
        if self.fail:
            raise RuntimeError("lamp gone")
        return self.state.dict()

    async def restore(self, snapshot, base=None):
        self.log.append(("restore", snapshot, base))

    async def status(self):
        return DeviceState(**vars(self.state)) if self.has_status else None

    async def turn(self, on):
        self.log.append(("turn", on))
        self.state.on = on


def manager(drivers: dict, placement: dict | None = None, **kw) -> SessionManager:
    placement = placement or {}
    specs = {k: DeviceSpec(k, d, placement.get(k, {})) for k, d in drivers.items()}
    tuning = Tuning()
    kw.setdefault("warmup", 0.01)
    kw.setdefault("status_poll", 0.02)
    m = SessionManager(specs, registry(Receiver(), tuning), **kw)
    m.tuning = tuning
    return m


class SessionBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.a, self.b = FakeDriver(), FakeDriver()
        self.p = manager({"a": self.a, "b": self.b})

    async def asyncTearDown(self):
        await self.p.close()


class TestSession(SessionBase):
    async def test_start_prepares_then_renders(self):
        self.p.start(["a", "b", "x"], FIRE, 40)
        self.assertEqual(self.p.running("a"), FIRE)                 # already while preparing
        self.assertIsNone(self.p.running("x"))
        self.assertIsNone(self.p.rt.owner("a"))
        await asyncio.sleep(0.05)
        ba, bb = self.p.rt.owner("a"), self.p.rt.owner("b")
        self.assertIs(ba, bb)                                       # coupled: one fire
        self.assertEqual(ba.devices["a"].brightness, 0.4)
        self.assertEqual(len(ba.devices["a"].points), 7)
        self.assertEqual(self.a.log[:2], ["prepare", "start"])      # take before realtime on
        self.assertEqual(self.p.snapshots["a"]["brightness"], 40)

    async def test_stop_during_prepare(self):
        self.p.start(["a"], PRIDE, 50)
        self.assertEqual(self.p.stop("a"), 50)
        await asyncio.sleep(0.05)
        self.assertIsNone(self.p.rt.owner("a"))
        self.assertIsNone(self.p.running("a"))

    async def test_switch_effect_hands_over(self):
        self.p.start(["a"], PRIDE, 50)
        await asyncio.sleep(0.05)
        n = len(self.a.log)
        self.p.start(["a"], FIRE, 70)
        self.assertEqual(self.p.running("a"), FIRE)
        self.assertEqual(len(self.a.log), n)                        # no prepare, no restart, no flash
        self.assertEqual(self.p.rt.owner("a").devices["a"].brightness, 0.7)

    async def test_concurrent_starts_last_wins(self):
        self.p.start(["a"], PRIDE, 50)
        self.p.start(["a"], FIRE, 60)
        await asyncio.sleep(0.05)
        self.assertEqual(self.p.running("a"), FIRE)
        self.assertEqual(len(self.p.rt.bindings), 1)

    async def test_set_base(self):
        self.p.start(["a"], PRIDE, 50)
        await asyncio.sleep(0.05)
        self.p.set_base("a", 20)
        self.assertEqual(self.p.base("a"), 20)
        self.assertEqual(self.p.rt.owner("a").devices["a"].brightness, 0.2)

    async def test_lamp_off_ends_effect(self):
        self.p.grace = 0.0
        self.p.start(["a"], PRIDE, 50)
        await asyncio.sleep(0.05)
        self.a.state.on = False                                     # switched off by its user
        await asyncio.sleep(0.2)
        self.assertIsNone(self.p.running("a"))
        self.assertIsNone(self.p.base("a"))
        self.assertFalse(any(isinstance(e, tuple) and e[0] == "restore" for e in self.a.log))   # off stays off

    async def test_no_status_reply_does_not_release(self):
        self.a.has_status = False
        self.p.grace = 0.0
        self.p.start(["a"], PRIDE, 50)
        await asyncio.sleep(0.15)
        self.assertEqual(self.p.running("a"), PRIDE)

    async def test_grace_protects_start(self):
        self.p.start(["a"], PRIDE, 50)                              # grace 4 s
        await asyncio.sleep(0.05)
        self.a.state.on = False
        await asyncio.sleep(0.1)
        self.assertEqual(self.p.running("a"), PRIDE)

    async def test_driver_failure_still_starts(self):
        self.a.fail = True
        self.p.start(["a"], PRIDE, 50)
        await asyncio.sleep(0.05)
        self.assertEqual(self.p.running("a"), PRIDE)

    async def test_close_restores(self):
        self.p.start(["a"], PRIDE, 35)
        await asyncio.sleep(0.05)
        await self.p.close()
        self.assertIsNone(self.p.rt.owner("a"))
        self.assertIn("stop", self.a.log)
        restore = [e for e in self.a.log if isinstance(e, tuple) and e[0] == "restore"]
        self.assertEqual(len(restore), 1)
        self.assertEqual((restore[0][1]["brightness"], restore[0][2]), (40, 35))

    async def test_stop_restores_and_without_restore_leaves_lamp(self):
        self.p.start(["a", "b"], PRIDE, 45)
        await asyncio.sleep(0.05)
        self.p.stop("a")
        self.p.stop("b", restore=False)
        await asyncio.sleep(0.01)
        self.assertEqual([e[0] for e in self.a.log if isinstance(e, tuple)], ["restore"])
        self.assertIn("stop", self.a.log)
        self.assertNotIn("stop", self.b.log)                         # caller takes over
        self.assertFalse(any(isinstance(e, tuple) for e in self.b.log))

    async def test_effect_error_restores(self):
        self.p.start(["a"], PRIDE, 45)
        await asyncio.sleep(0.05)
        self.p.rt.owner("a").effect.advance = None                  # broken effect
        await asyncio.sleep(0.1)
        self.assertIsNone(self.p.running("a"))
        self.assertEqual(self.a.log[-1][0], "restore")
        self.assertEqual(self.a.log[-1][2], 45)

    async def test_turn_stops_effect_without_restore(self):
        self.p.start(["a"], PRIDE, 45)
        await asyncio.sleep(0.05)
        await self.p.turn("a", False)
        self.assertIsNone(self.p.running("a"))
        self.assertEqual(self.a.log[-1], ("turn", False))
        self.assertNotIn("stop", self.a.log)

    async def test_unknown_effect(self):
        with self.assertRaises(KeyError):
            self.p.start(["a"], "disco", 50)


class TestSessionCalibration(SessionBase):
    async def test_gain_from_placement_and_live_switch(self):
        self.p.devices["a"].placement = {"side": "l", "gain": [1, 0.8, 0.6]}
        self.p.start(["a", "b"], AMBIENT, 50)
        await asyncio.sleep(0.05)
        da = self.p.rt.owner("a").devices["a"]
        db = self.p.rt.owner("b").devices["b"]
        self.assertEqual(da.gain, [1.0, 0.8, 0.6])
        self.assertEqual(db.gain, [1.0, 1.0, 1.0])
        self.assertEqual(da.points[0][0], -1.0)
        self.p.set_calibrate(False)
        self.assertFalse(da.calibrate)
        self.p.set_calibrate(True)
        self.assertTrue(da.calibrate)

    async def test_curve_live_switch_and_new_devices(self):
        self.assertEqual(self.p.override, {})
        self.p.start(["a"], AMBIENT, 50)
        await asyncio.sleep(0.05)
        da = self.p.rt.owner("a").devices["a"]
        self.assertEqual(da.curve, "codes")
        self.p.set_curve("srgb")
        self.assertEqual(da.curve, "srgb")
        self.assertEqual(self.p.rt.stats()["devices"]["a"]["curve"], "srgb")
        with self.assertRaises(ValueError):
            self.p.set_curve("nope")
        self.assertEqual(da.curve, "srgb")
        self.p.start(["b"], AMBIENT, 50)
        await asyncio.sleep(0.05)
        self.assertEqual(self.p.rt.owner("b").devices["b"].curve, "srgb")
        self.p.set_curve(1)
        self.assertEqual(da.curve, "codes")

    async def test_floor_live_switch_and_new_devices(self):
        self.p.start(["a"], AMBIENT, 50)
        await asyncio.sleep(0.05)
        da = self.p.rt.owner("a").devices["a"]
        self.p.set_floor(0.06)
        self.assertEqual(da.floor, 0.06)
        self.assertEqual(self.p.rt.stats()["devices"]["a"]["floor"], 0.06)
        with self.assertRaises(ValueError):
            self.p.set_floor(2)
        self.assertEqual(da.floor, 0.06)
        self.p.start(["b"], AMBIENT, 50)
        await asyncio.sleep(0.05)
        self.assertEqual(self.p.rt.owner("b").devices["b"].floor, 0.06)

    async def test_tone_per_lamp_from_placement(self):
        self.p.devices["a"].placement = {"side": "l", "curve": 1.3, "floor": 0.05}
        self.p.devices["b"].placement = {"side": "r", "curve": "broken", "floor": 9}
        self.p.start(["a", "b"], AMBIENT, 50)
        await asyncio.sleep(0.05)
        da = self.p.rt.owner("a").devices["a"]
        db = self.p.rt.owner("b").devices["b"]
        self.assertEqual((da.curve, da.floor), (1.3, 0.05))
        self.assertEqual((db.curve, db.floor), ("codes", 0.0))      # invalid -> default
        self.p.set_curve(1.6)
        self.p.set_floor(0.03)
        self.assertEqual((da.curve, da.floor), (1.6, 0.03))
        self.assertEqual((db.curve, db.floor), (1.6, 0.03))
        self.p.set_curve(None)
        self.p.set_floor(None)
        self.assertEqual((da.curve, da.floor), (1.3, 0.05))
        self.assertEqual(self.p.effective("b"), {"curve": "codes", "floor": 0.0, "tau": 0.18})

    async def test_tau_per_lamp_and_override_never_below_min(self):
        self.p.devices["a"].placement = {"side": "l", "tau": 0.13}
        self.p.devices["b"].placement = {"side": "r", "tau": 0.05}
        self.p.start(["a", "b"], AMBIENT, 50)
        await asyncio.sleep(0.05)
        da = self.p.rt.owner("a").devices["a"]
        db = self.p.rt.owner("b").devices["b"]
        self.assertEqual(da.tau, 0.13)
        self.assertEqual(db.tau, 0.18)                              # below MIN_TAU -> default
        with self.assertRaises(ValueError):
            self.p.set_tone("tau", 0.05)
        self.p.set_tone("tau", 0.1)
        self.assertEqual((da.tau, db.tau), (0.1, 0.1))
        self.p.set_tone("tau", None)
        self.assertEqual(da.tau, 0.13)

    async def test_reference_calibration_per_lamp(self):
        for k in ("a", "b"):
            self.p.devices[k].placement = {"side": "l" if k == "a" else "r", "curve": 1.4, "floor": 0.04, "tau": 0.10}
        self.p.start(["a", "b"], AMBIENT, 50)
        await asyncio.sleep(0.05)
        for k in ("a", "b"):
            d = self.p.rt.owner(k).devices[k]
            self.assertEqual((d.curve, d.floor, d.tau), (1.4, 0.04, 0.1))


class TestSessionResume(SessionBase):
    """Running effects survive a restart (state file); switched off by hand stays off."""

    async def asyncSetUp(self):
        await SessionBase.asyncSetUp(self)
        self.dir = tempfile.TemporaryDirectory()
        self.file = Path(self.dir.name) / "state.json"
        self.p.state_file = self.file

    async def asyncTearDown(self):
        await SessionBase.asyncTearDown(self)
        self.dir.cleanup()

    def saved(self):
        return json.loads(self.file.read_text())["devices"]

    async def test_start_stop_written_close_keeps(self):
        self.p.start(["a", "b"], AMBIENT, 60)
        self.assertEqual({k: (v["effect"], v["base"]) for k, v in self.saved().items()},
                         {"a": (AMBIENT, 60), "b": (AMBIENT, 60)})
        self.p.stop("b")
        self.assertEqual(list(self.saved()), ["a"])
        await asyncio.sleep(0.05)
        self.assertEqual(self.saved()["a"]["snapshot"]["brightness"], 40)   # pre-take state persisted
        await self.p.close()                        # shutdown: file stays for resume()
        self.assertEqual(list(self.saved()), ["a"])

    async def test_manual_off_forgets(self):
        self.p.start(["a"], AMBIENT, 60)
        self.p._released("a", "guard")
        self.assertEqual(self.saved(), {})

    async def test_resume_only_lamps_that_are_on(self):
        self.file.write_text(json.dumps({"version": 1, "devices": {
            "a": {"effect": AMBIENT, "base": 70, "snapshot": {"on": True, "brightness": 12}},
            "b": {"effect": AMBIENT, "base": 70},
            "x": {"effect": "nonexistent", "base": 70}}}))
        self.b.state.on = False
        await self.p.resume(wait=0.1)
        self.assertEqual(self.p.running("a"), AMBIENT)
        self.assertEqual(self.p.base("a"), 70)
        self.assertIsNone(self.p.running("b"))
        self.assertEqual(list(self.saved()), ["a"])
        await asyncio.sleep(0.05)
        self.assertEqual(self.p.snapshots["a"]["brightness"], 12)  # the original pre-take state wins

    async def test_resume_without_status(self):
        self.file.write_text(json.dumps({"version": 1, "devices": {"a": {"effect": PRIDE, "base": 50}}}))
        self.a.has_status = False
        await self.p.resume(wait=0.05)
        self.assertIsNone(self.p.running("a"))                      # unknown state: not resumed by default
        self.p.resume_without_status = True
        self.file.write_text(json.dumps({"version": 1, "devices": {"a": {"effect": PRIDE, "base": 50}}}))
        await self.p.resume(wait=0.05)
        self.assertEqual(self.p.running("a"), PRIDE)

    async def test_resume_without_file_or_broken_file(self):
        await self.p.resume(wait=0.1)
        self.file.write_text("{broken")
        await self.p.resume(wait=0.1)
        self.assertIsNone(self.p.running("a"))


class FakeHub:
    """Stands in for the status listener on port 4002: answers devStatus with a fixed state."""
    available = True

    def __init__(self, data):
        self.data = data

    async def request(self, ip, send, timeout=1.0):
        send()
        return self.data


def decode(raw: bytes):
    m = json.loads(raw)["msg"]
    if m["cmd"] == "razer":
        return ("razer", list(base64.b64decode(m["data"]["pt"]))[:6])
    return (m["cmd"], m["data"])


class TestGoveeSession(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sock, govee._sock = govee._sock, FakeSock()

    async def asyncTearDown(self):
        govee._sock = self.sock

    async def run_session(self, status):
        drv = govee.GoveeLan("192.0.2.7", hub=FakeHub(status), command_gap=0)
        drv.warmup = 0.0
        p = manager({"lamp": drv})
        p.start(["lamp"], PRIDE, 30)
        await asyncio.sleep(0.12)
        p.stop("lamp")
        await asyncio.sleep(0.02)
        await p.close()
        return [decode(x) for x in govee._sock.sent]

    async def test_take_and_restore_rgb_lamp(self):
        st = {"onOff": 1, "brightness": 55, "color": {"r": 10, "g": 20, "b": 30}, "colorTemInKelvin": 0}
        cmds = await self.run_session(st)
        names = [c[0] for c in cmds]
        self.assertEqual(names[:4], ["devStatus", "turn", "colorwc", "brightness"])
        self.assertEqual(cmds[2][1]["color"], {"r": 10, "g": 20, "b": 30})   # its own colour
        self.assertEqual(cmds[3][1], {"value": 100})
        self.assertEqual(cmds[4], ("razer", [0xBB, 0, 1, 0xB1, 1, govee.ON[-1] ^ 0xBB ^ 1 ^ 0xB1]))
        self.assertEqual(cmds[5][1][:5], [0xBB, 0, 0x20, 0xB0, 1])           # frames
        tail = cmds[-3:]
        self.assertEqual(tail[0], ("razer", [0xBB, 0, 1, 0xB1, 0, 0xBB ^ 1 ^ 0xB1]))   # realtime off first
        self.assertEqual(tail[1], ("colorwc", {"color": {"r": 10, "g": 20, "b": 30}, "colorTemInKelvin": 0}))
        self.assertEqual(tail[2], ("brightness", {"value": 55}))

    async def test_white_lamp_gets_fallback_then_white_back(self):
        st = {"onOff": 1, "brightness": 80, "color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": 2700}
        cmds = await self.run_session(st)
        self.assertEqual(cmds[2][1]["color"], dict(zip("rgb", govee.FALLBACK)))   # razer ignores white mode
        self.assertEqual(cmds[-2][1]["colorTemInKelvin"], 2700)

    async def test_lamp_that_was_off_goes_off_again(self):
        cmds = await self.run_session({"onOff": 0, "brightness": 80, "colorTemInKelvin": 0})
        self.assertEqual(cmds[-1], ("turn", {"value": 0}))

    async def test_no_status_reply_restores_brightness_only(self):
        cmds = await self.run_session(None)
        self.assertEqual(cmds[-1], ("brightness", {"value": 30}))   # what the reference did via HA


if __name__ == "__main__":
    unittest.main()

"""Engine core: runtime, scheduler, Govee razer stream, stripes. Ported from the reference tests
(test_light.py); session tests (formerly Patterns with a fake Home Assistant) are in test_session.py."""
import asyncio
import socket
import time
import unittest

import ambientlightengine.drivers.govee as govee
from ambientlightengine.drivers.govee import GoveeLan as GoveeRazer
from ambientlightengine.effects import PRIDE, Fire, Stripes
from ambientlightengine.engine import Device, Effect, Runtime, column
from ambientlightengine.engine.mapper import MIN_TAU


class FakeBackend:
    def __init__(self, warmup=0.0, fail=None):
        self.warmup, self.fail = warmup, fail
        self.frames, self.log = [], []

    def start(self):
        self.log.append("start")

    def stop(self):
        self.log.append("stop")

    def show(self, rgb):
        if self.fail:
            raise self.fail
        self.frames.append(list(rgb))
        return True


class Boom(Effect):
    def advance(self, dt):
        raise RuntimeError("broken")

    def sample(self, points):
        return []


def dev(backend=None, n=7, **kw):
    return Device(backend or FakeBackend(), column(n), **kw)


class TestRuntime(unittest.TestCase):
    def test_deterministic(self):
        """Same seed -> bit-identical frames, independent of clock and run."""
        runs = []
        for _ in range(2):
            rt, b = Runtime(), FakeBackend()
            rt.play("f", Fire(seed=7), {"a": dev(b)})
            for _ in range(400):
                rt.tick(0.05)
            runs.append(b.frames)
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(len(runs[0]), 400)

    def test_matches_pipeline(self):
        """Runtime does not change the picture: identical to Fire -> Device.map by hand."""
        rt, b = Runtime(), FakeBackend()
        rt.play("f", Fire(seed=3), {"a": dev(b)})
        f, d = Fire(seed=3), dev()
        for i in range(200):
            rt.tick(0.05)
            f.advance(0.05)
            self.assertEqual(b.frames[i], d.map(f.sample(d.points), 0.05))

    def test_exclusive_and_handover(self):
        """A lamp belongs to exactly one effect; takeover without restart, state is kept."""
        rt, ba, bb = Runtime(), FakeBackend(), FakeBackend()
        a = rt.play("A", Fire(seed=1), {"a": dev(ba), "b": dev(bb)})
        for _ in range(20):
            rt.tick(0.05)
        last = bb.frames[-1]
        b2 = rt.play("B", Stripes([(255, 0, 0)]), {"b": dev(bb)})
        self.assertIs(rt.owner("b"), b2)
        self.assertIs(rt.owner("a"), a)
        self.assertEqual(bb.log, ["start"])            # no stop/start on takeover
        rt.tick(0.05)
        self.assertLess(abs(bb.frames[-1][0] - last[0]), 80)   # soft transition, no jump
        rt.play("C", Stripes([(0, 0, 255)]), {"a": dev(ba)})
        self.assertNotIn(a, rt.bindings)               # an empty effect is dropped
        self.assertEqual(len(rt.bindings), 2)
        self.assertEqual(sorted(rt.owners), ["a", "b"])

    def test_release_cleans_up_once(self):
        rt, b = Runtime(), FakeBackend()
        seen = []
        rt.play("f", Fire(), {"a": dev(b)}, on_release=lambda k, r: seen.append((k, r)))
        rt.release("a")
        rt.release("a")
        self.assertEqual(b.log, ["start", "stop"])
        self.assertEqual(seen, [("a", "stop")])
        self.assertEqual(rt.bindings, [])
        rt.play("f", Fire(), {"a": dev(b)})
        rt.release("a", restore=False)                  # the caller takes over itself
        self.assertEqual(b.log, ["start", "stop", "start"])

    def test_effect_error_isolated(self):
        rt, bad, good = Runtime(), FakeBackend(), FakeBackend()
        seen = []
        rt.play("boom", Boom(), {"x": dev(bad)}, on_release=lambda k, r: seen.append(r))
        rt.play("ok", Fire(seed=1), {"y": dev(good)})
        rt.tick(0.05)
        rt.tick(0.05)
        self.assertEqual(bad.log, ["start", "stop"])
        self.assertEqual(seen, ["error"])
        self.assertEqual(len(good.frames), 2)

    def test_backend_error_isolated(self):
        rt, bad, good = Runtime(), FakeBackend(fail=ValueError("x")), FakeBackend()
        rt.play("f", Fire(seed=1), {"x": dev(bad), "y": dev(good)})
        rt.tick(0.05)
        rt.tick(0.05)
        self.assertIsNone(rt.owner("x"))
        self.assertEqual(bad.log, ["start", "stop"])
        self.assertEqual(len(good.frames), 2)

    def test_warmup_no_frames_then_fade_in(self):
        rt, b = Runtime(), FakeBackend(warmup=1.0)
        rt.play("s", Stripes([(255, 255, 255)]), {"a": dev(b, brightness=1.0)})
        for _ in range(19):
            rt.tick(0.05)
        self.assertEqual(b.frames, [])
        rt.tick(0.05)
        self.assertEqual(len(b.frames), 1)
        self.assertLess(b.frames[0][0], 255 * 0.5)       # fades in from black

    def test_guard_releases(self):
        rt, b, alive = Runtime(), FakeBackend(), {"a": True}
        seen = []
        rt.play("f", Fire(), {"a": dev(b)}, guard=lambda k: alive[k], on_release=lambda k, r: seen.append(r))
        rt.tick(0.05)
        alive["a"] = False
        rt.tick(0.05)
        self.assertEqual(seen, ["guard"])
        self.assertEqual(b.log, ["start", "stop"])
        self.assertEqual(len(b.frames), 1)

    def test_static_keepalive(self):
        """Static field: unchanged frames only as keepalive (~1/s), not 20/s."""
        rt, b = Runtime(), FakeBackend()
        rt.play("s", Stripes([(10, 20, 30)]), {"a": dev(b, tau=MIN_TAU)})
        for _ in range(20 * 10):
            rt.tick(0.05)
        st = rt.stats()["devices"]["a"]
        self.assertEqual(st["rendered"], 200)
        self.assertLess(st["sent"], 40)
        self.assertGreaterEqual(st["sent"], 10)
        self.assertIsNone(st["displayed"])

    def test_brightness_and_smoothing_limits(self):
        d = dev(brightness=7.0, tau=0.0)
        self.assertEqual(d.tau, MIN_TAU)
        for _ in range(100):
            out = d.map([(5.0, 1.0, -1.0)] * 7, 0.05)
        self.assertEqual(out[:3], [255, 255, 0])
        d = dev(brightness=0.3)
        first = d.map([(1.0, 1.0, 1.0)] * 7, 0.05)
        self.assertLess(first[0], 0.3 * 255 * 0.3)      # black->white jump is damped


class TestScheduler(unittest.IsolatedAsyncioTestCase):
    async def test_no_burst_on_overload(self):
        """If the clock stalls, missed frames are dropped instead of sent late."""
        rt, b = Runtime(fps=20), FakeBackend()
        stamps = []
        orig = b.show

        def show(rgb):
            stamps.append(time.monotonic())
            return orig(rgb)
        b.show = show
        rt.play("f", Fire(seed=1), {"a": dev(b)})
        await asyncio.sleep(0.2)
        time.sleep(0.5)                                  # Loop blockiert: ~10 Takte verpasst
        await asyncio.sleep(0.2)
        await rt.close()
        gaps = [y - x for x, y in zip(stamps, stamps[1:])]
        self.assertGreater(rt.dropped, 5)
        self.assertLess(len(stamps), 20)                 # 0.9 s @ 20 fps would be 18 without a stall
        self.assertFalse(any(g < 0.02 for g in gaps[1:]), gaps)   # no burst
        self.assertEqual(rt.frames, len(stamps))
        self.assertGreater(rt.t, 0.55)                   # one large step, capped at MAX_STEP

    async def test_cancel_and_close_clean_up(self):
        rt, b = Runtime(), FakeBackend()
        rt.play("f", Fire(), {"a": dev(b)})
        await asyncio.sleep(0.1)
        rt.task.cancel()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(b.log, ["start", "stop"])
        rt2, b2 = Runtime(), FakeBackend()
        rt2.play("f", Fire(), {"a": dev(b2)})
        await asyncio.sleep(0.1)
        await rt2.close()
        self.assertEqual(b2.log, ["start", "stop"])
        self.assertIsNone(rt2.task)

    async def test_loop_stops_when_idle_and_restarts(self):
        rt, b = Runtime(), FakeBackend()
        rt.play("f", Fire(), {"a": dev(b)})
        await asyncio.sleep(0.1)
        rt.release("a")
        await asyncio.sleep(0.1)
        self.assertTrue(rt.task.done())
        rt.play("f", Fire(), {"a": dev(b)})
        await asyncio.sleep(0.1)
        self.assertFalse(rt.task.done())
        await rt.close()


class FakeSock:
    def __init__(self):
        self.fail, self.sent = None, []

    def sendto(self, data, addr):
        if self.fail:
            raise self.fail
        self.sent.append(data)


class TestGovee(unittest.TestCase):
    def setUp(self):
        self.orig, govee._sock = govee._sock, FakeSock()

    def tearDown(self):
        govee._sock = self.orig

    def test_recovery_resends_on(self):
        g = GoveeRazer("192.0.2.1")
        g.start()
        self.assertTrue(g.show([1] * 21))
        govee._sock.fail = OSError(65, "No route to host")
        self.assertFalse(g.show([1] * 21))
        self.assertTrue(g.lost)
        govee._sock.fail = None
        govee._sock.sent.clear()
        self.assertTrue(g.show([2] * 21))
        self.assertEqual(govee._sock.sent[0], govee.packet(govee.ON))   # Echtzeit erneut an
        self.assertEqual(len(govee._sock.sent), 2)

    def test_full_buffer_drops_frame(self):
        g = GoveeRazer("192.0.2.1")
        govee._sock.fail = BlockingIOError()
        self.assertFalse(g.show([1] * 21))
        self.assertFalse(g.lost)                         # no network error, only dropped

    def test_profile_h6076(self):
        g = GoveeRazer("192.0.2.1")
        self.assertEqual((g.profile.segments, g.warmup), (7, 1.0))
        g.show([0] * 21)
        raw = govee._sock.sent[-1]
        import base64
        import json
        pt = base64.b64decode(json.loads(raw)["msg"]["data"]["pt"])
        self.assertEqual(list(pt[:6]), [0xBB, 0, 0x20, 0xB0, 1, 7])


class TestStripes(unittest.TestCase):
    def test_pride_on_7_segments(self):
        s = Stripes(PRIDE)
        out = [tuple(round(c * 255) for c in rgb) for rgb in s.sample(column(7))]
        P = PRIDE
        self.assertEqual(out, [P[0], P[1], P[2], P[3], P[3], P[4], P[5]])

    def test_pride_bytes_like_before(self):
        """Like the old loop: colour x strength, no gamma (after settling)."""
        d = dev(brightness=0.6)
        s = Stripes([(228, 3, 3)])
        for _ in range(200):
            out = d.map(s.sample(d.points), 0.05)
        self.assertEqual(out[:3], [round(228 * 0.6), round(3 * 0.6), round(3 * 0.6)])


class TestGoveeProfiles(unittest.TestCase):
    def test_h607c_documented_untested(self):
        p = govee.PROFILES["H607C"]
        self.assertEqual((p.segments, p.tested), (13, False))
        self.assertTrue(govee.PROFILES["H6076"].tested)


if __name__ == "__main__":
    unittest.main()

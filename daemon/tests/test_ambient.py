"""ALP receiver and ambient effect (ported from the reference test_ambient.py)."""
import asyncio
import json
import socket
import unittest

from ambientlightengine.effects import Ambient
from ambientlightengine.effects.ambient import IDLE, SLEW, at
from ambientlightengine.engine import column
from ambientlightengine.sources import Receiver
from ambientlightengine.sources import alp


def frame(seq, l=None, r=None, src="app.test", hz=10, **extra):
    m = {"alp": 1, "src": src, "seq": seq, "t": seq * 100, "hz": hz, "edges": {}}
    if l is not None:
        m["edges"]["l"] = l
    if r is not None:
        m["edges"]["r"] = r
    m["edges"].update(extra.pop("edges", {}))
    m.update(extra)
    return json.dumps(m).encode()


def stop(seq, src="app.test"):
    return json.dumps({"alp": 1, "src": src, "seq": seq, "t": 0, "stop": True}).encode()


RED, BLUE, WHITE, BLACK = [255, 0, 0], [0, 0, 255], [255, 255, 255], [0, 0, 0]


class ParseTest(unittest.TestCase):
    def test_frame(self):
        f = alp.parse(frame(3, l=[RED, BLUE], r=[WHITE], pos=1234))
        self.assertEqual((f.src, f.seq, f.hz, f.pos), ("app.test", 3, 10.0, 1234))
        self.assertEqual(f.edges["l"], [(255, 0, 0), (0, 0, 255)])

    def test_stop(self):
        self.assertIsInstance(alp.parse(stop(9)), alp.Stop)

    def test_invalid(self):
        for bad in [b"", b"\xff", b"[]", b'{"alp":2,"src":"a","seq":1,"hz":10,"edges":{"l":[[1,2,3]]}}',
                    frame(1, l=[[256, 0, 0]]), frame(1, l=[[1, 2]]), frame(1, l=[]), frame(1),
                    frame(1, l=[RED], hz=0), frame(1, l=[RED], src=""), frame(True, l=[RED]),
                    frame(1, l=[RED] * (alp.MAX_FIELDS + 1)), frame(1, l=[[1.5, 0, 0]])]:
            self.assertIsNone(alp.parse(bad), bad)

    def test_top_bottom_only(self):
        self.assertIsNotNone(alp.parse(frame(1, edges={"t": [RED], "b": [BLUE]})))


class ReceiverTest(unittest.TestCase):
    def test_live_stale_stop_timeout(self):
        r = Receiver()
        r.feed(frame(5, l=[RED]), now=0.0)
        self.assertEqual(r.current(0.1).seq, 5)
        r.feed(frame(4, l=[BLUE]), now=0.2)            # stale (UDP does not preserve order)
        self.assertEqual(r.current(0.2).edges["l"], [(255, 0, 0)])
        self.assertEqual(r.senders["app.test"].stale, 1)
        r.feed(stop(6), now=0.3)
        self.assertIsNone(r.current(0.3))
        r.feed(frame(1, l=[BLUE]), now=0.4)            # after a stop every seq is accepted (restart)
        self.assertEqual(r.current(0.4).seq, 1)
        self.assertIsNone(r.current(1.41))             # 1 s Stille
        r.feed(frame(0, l=[RED]), now=1.5)             # after a timeout every seq is accepted
        self.assertIsNotNone(r.current(1.5))

    def test_first_sender_keeps_the_light(self):
        r = Receiver()
        r.feed(frame(1, l=[RED], src="a"), now=0.0)
        r.feed(frame(1, l=[BLUE], src="b"), now=0.1)   # started later: no takeover
        r.feed(frame(2, l=[RED], src="a"), now=0.2)
        self.assertEqual(r.current(0.2).src, "a")
        r.feed(frame(2, l=[BLUE], src="b"), now=0.3)
        r.feed(stop(3, src="a"), now=0.4)              # only when a stops
        self.assertEqual(r.current(0.4).src, "b")

    def test_refused_sender(self):
        r = Receiver(allow=lambda addr: addr == "10.0.0.5")
        r.feed(frame(1, l=[RED]), "10.0.0.9", now=0.0)
        self.assertIsNone(r.current(0.0))
        self.assertEqual(r.refused, 1)
        r.feed(frame(2, l=[RED]), "10.0.0.5", now=0.0)
        self.assertIsNotNone(r.current(0.0))

    def test_allow(self):
        private = alp.Allow()
        self.assertTrue(private("192.168.1.20"))
        self.assertTrue(private("10.1.2.5"))
        self.assertFalse(private("8.8.8.8"))
        self.assertFalse(private("junk"))
        hosts = alp.Allow(["localhost"])
        self.assertFalse(hosts("127.0.0.1"))           # only after resolving
        asyncio.run(hosts.refresh())
        self.assertTrue(hosts("127.0.0.1"))
        self.assertFalse(hosts("10.0.0.1"))

    def test_invalid_counted(self):
        r = Receiver()
        r.feed(b"junk", now=0)
        self.assertEqual((r.received, r.invalid, r.current(0)), (1, 1, None))


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def run(effect, clock, seconds, fps=20):
    for _ in range(round(seconds * fps)):
        clock.t += 1 / fps
        effect.advance(1 / fps)


class AmbientTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.rx = Receiver(clock=self.clock)
        self.fx = Ambient(self.rx)
        self.seq = 0

    def send(self, **kw):
        self.seq += 1
        self.rx.feed(frame(self.seq, **kw))

    def play(self, seconds, **kw):
        """Like a real sender: the same frame at 10 Hz, the engine at 20 fps."""
        for _ in range(round(seconds * 10)):
            self.send(**kw)
            run(self.fx, self.clock, 0.1)

    def test_sides_and_orientation(self):
        # left: red at the bottom, blue at the top; right: white everywhere
        self.play(0.6, l=[RED, RED, BLUE, BLUE], r=[WHITE])
        lamp_l, lamp_r, middle = column(7, -1), column(7, 1), column(7, 0)
        low, high = self.fx.sample(lamp_l)[0], self.fx.sample(lamp_l)[6]
        self.assertGreater(low[0], 0.99)
        self.assertLess(low[2], 0.01)
        self.assertGreater(high[2], 0.99)
        self.assertEqual(self.fx.sample(lamp_r)[3], (1.0, 1.0, 1.0))
        m = self.fx.sample(middle)[0]                    # mean of bottom left (red) and right (white)
        self.assertAlmostEqual(m[0], 1.0, places=3)
        self.assertAlmostEqual(m[1], 0.5, places=3)

    def test_slew_limits_flashes(self):
        self.play(1.5, l=[BLACK], r=[BLACK])
        self.send(l=[WHITE], r=[WHITE])                # flash: black -> white in one frame
        run(self.fx, self.clock, 0.1)
        v = self.fx.sample([(-1, 0.5)])[0][0]
        self.assertAlmostEqual(v, SLEW * 0.1, places=6)
        # strobe at 10 Hz: the lamp stays in a narrow band, no full swing
        lo, hi = 1.0, 0.0
        for i in range(40):
            self.send(l=[WHITE if i % 2 else BLACK], r=[BLACK])
            run(self.fx, self.clock, 0.1)
            v = self.fx.sample([(-1, 0.5)])[0][0]
            lo, hi = min(lo, v), max(hi, v)
        self.assertLess(hi - lo, SLEW * 0.1 + 1e-9)

    def test_fades_to_idle_without_sender(self):
        self.play(1.0, l=[RED] * 7, r=[RED] * 7)
        self.assertIsNotNone(self.fx.src)
        self.rx.feed(stop(self.seq + 1))
        run(self.fx, self.clock, 0.05)
        self.assertIsNone(self.fx.src)
        before = self.fx.sample([(-1, 0.5)])[0]
        self.assertGreater(before[0], 0.9)             # no jump, slow fade-out
        run(self.fx, self.clock, 4.0)
        for c, i in zip(self.fx.sample([(-1, 0.1)])[0], IDLE):
            self.assertAlmostEqual(c, i, places=6)

    def test_timeout_without_stop(self):
        self.send(l=[RED], r=[RED])
        run(self.fx, self.clock, 0.5)
        run(self.fx, self.clock, 1.1)                  # Sender verstummt, Stop ging verloren
        self.assertIsNone(self.fx.src)

    def test_combined_brightness_bounded(self):
        # both lamps jump from black to white at the same time: the sum does not rise faster than one field
        self.play(1.0, l=[BLACK] * 7, r=[BLACK] * 7)
        self.send(l=[WHITE] * 7, r=[WHITE] * 7)
        run(self.fx, self.clock, 0.05)
        both = self.fx.sample(column(7, -1) + column(7, 1))
        mean = sum(sum(c) / 3 for c in both) / len(both)
        self.assertLessEqual(mean, SLEW * 0.05 + 1e-9)

    def test_interpolates_between_fields(self):
        self.assertEqual(at([[0, 0, 0], [1, 1, 1]], 0.5), (0.5, 0.5, 0.5))
        self.assertEqual(at([[0, 0, 0], [1, 1, 1]], 0.0), (0, 0, 0))
        self.assertEqual(at([[0.2, 0.2, 0.2]], 0.9), (0.2, 0.2, 0.2))

    def test_top_bottom_fallback(self):
        self.play(1.0, edges={"t": [RED], "b": [BLUE]})
        c = self.fx.sample([(-1, 0.5)])[0]
        self.assertAlmostEqual(c[0], 0.5, places=6)
        self.assertAlmostEqual(c[2], 0.5, places=6)


class ListenTest(unittest.TestCase):
    def test_udp(self):
        async def go():
            rx = Receiver()
            transport = await alp.listen(rx, "127.0.0.1", 0)
            port = transport.get_extra_info("sockname")[1]
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.sendto(frame(1, l=[RED]), ("127.0.0.1", port))
            s.sendto(b"junk", ("127.0.0.1", port))
            for _ in range(50):
                await asyncio.sleep(0.01)
                if rx.received == 2:
                    break
            s.close()
            transport.close()
            return rx
        rx = asyncio.run(go())
        self.assertEqual(rx.current().src, "app.test")
        self.assertEqual(rx.invalid, 1)


class PlacementTest(unittest.TestCase):
    def test_points(self):
        from ambientlightengine.engine import points
        self.assertEqual(points(2, None), [(0.0, 0.25), (0.0, 0.75)])
        self.assertEqual(points(2, {"side": "l"}), [(-1.0, 0.25), (-1.0, 0.75)])
        self.assertEqual(points(2, {"side": "r", "reverse": True}), [(1.0, 0.75), (1.0, 0.25)])


if __name__ == "__main__":
    unittest.main()

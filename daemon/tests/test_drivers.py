"""Driver wire formats and capabilities (Govee LAN commands, status listener, WLED DDP/DRGB/DNRGB).
No network: fake sockets, the status listener is fed datagrams directly."""
import asyncio
import json
import unittest

import ambientlightengine.drivers.govee as govee
import ambientlightengine.drivers.wled as wled
from tests.test_light import FakeSock


def cmd(raw):
    return json.loads(raw)["msg"]


class GoveeCommandTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.orig, govee._sock = govee._sock, FakeSock()
        self.g = govee.GoveeLan("192.0.2.5", command_gap=0)

    async def asyncTearDown(self):
        govee._sock = self.orig

    async def test_commands(self):
        await self.g.turn(True)
        await self.g.set_brightness(250)
        await self.g.set_color((300, 20, -1))
        await self.g.set_kelvin(2700)
        sent = [cmd(x) for x in govee._sock.sent]
        self.assertEqual(sent[0], {"cmd": "turn", "data": {"value": 1}})
        self.assertEqual(sent[1], {"cmd": "brightness", "data": {"value": 100}})
        self.assertEqual(sent[2]["data"], {"color": {"r": 255, "g": 20, "b": 0}, "colorTemInKelvin": 0})
        self.assertEqual(sent[3]["data"]["colorTemInKelvin"], 2700)

    async def test_status_without_hub_is_none(self):
        self.assertIsNone(await self.g.status())
        self.assertFalse(self.g.caps.status)

    async def test_caps(self):
        c = self.g.caps
        self.assertEqual((c.kind, c.segments, c.session, c.keepalive_s, c.restore, c.exclusive),
                         ("govee_lan", 7, "keepalive", 60.0, "unknown", True))
        self.assertIn("rgb_mode", c.preconditions)
        self.assertFalse(govee.GoveeLan("192.0.2.5", govee.PROFILES["H607C"]).caps.tested)

    def test_parse_status(self):
        st = govee.parse_status({"onOff": 1, "brightness": 64, "color": {"r": 1, "g": 2, "b": 3},
                                 "colorTemInKelvin": 0})
        self.assertEqual((st.on, st.brightness, st.rgb, st.kelvin), (True, 64, (1, 2, 3), 0))
        self.assertIsNone(govee.parse_status({}).on)


class StatusHubTest(unittest.IsolatedAsyncioTestCase):
    async def test_reply_dispatch_by_address(self):
        hub = govee.StatusHub()
        hub.available = True
        reply = json.dumps({"msg": {"cmd": "devStatus", "data": {"onOff": 0}}}).encode()

        def send():
            asyncio.get_running_loop().call_soon(hub.datagram_received, b"junk", ("192.0.2.5", 4003))
            asyncio.get_running_loop().call_soon(hub.datagram_received, reply, ("192.0.2.9", 4003))
            asyncio.get_running_loop().call_soon(hub.datagram_received, reply, ("192.0.2.5", 4003))
        data = await hub.request("192.0.2.5", send, timeout=0.5)
        self.assertEqual(data, {"onOff": 0})
        self.assertFalse(hub.waiting.get("192.0.2.5"))

    async def test_timeout_and_unavailable(self):
        hub = govee.StatusHub()
        self.assertIsNone(await hub.request("192.0.2.5", lambda: None))   # not bound
        hub.available = True
        self.assertIsNone(await hub.request("192.0.2.5", lambda: None, timeout=0.02))

    async def test_scan_collects(self):
        orig, govee._sock = govee._sock, FakeSock()
        try:
            hub = govee.StatusHub()
            hub.available = True
            ans = json.dumps({"msg": {"cmd": "scan", "data": {"ip": "192.0.2.5", "sku": "H6076"}}}).encode()
            asyncio.get_running_loop().call_later(0.01, hub.datagram_received, ans, ("192.0.2.5", 4001))
            found = await hub.scan(0.05)
            self.assertEqual(found, [{"ip": "192.0.2.5", "sku": "H6076"}])
            self.assertEqual(cmd(govee._sock.sent[0])["cmd"], "scan")
        finally:
            govee._sock = orig


class WledTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.orig, wled._sock = wled._sock, FakeSock()

    async def asyncTearDown(self):
        wled._sock = self.orig

    def test_drgb(self):
        w = wled.Wled("192.0.2.20", 3, protocol="drgb", timeout=2)
        self.assertTrue(w.show([1, 2, 3, 4, 5, 6, 7, 8, 9]))
        self.assertEqual(wled._sock.sent, [bytes([2, 2, 1, 2, 3, 4, 5, 6, 7, 8, 9])])
        with self.assertRaises(ValueError):
            wled.Wled("h", 491, protocol="drgb")

    def test_dnrgb_chunks(self):
        rgb = [7] * (3 * 500)
        p = wled.dnrgb(rgb, 2)
        self.assertEqual(len(p), 2)
        self.assertEqual(list(p[0][:4]), [4, 2, 0, 0])
        self.assertEqual(list(p[1][:4]), [4, 2, 489 >> 8, 489 & 0xFF])
        self.assertEqual(len(p[1]) - 4, 3 * 11)

    def test_ddp(self):
        p = wled.ddp([9] * (3 * 600), seq=3)
        self.assertEqual(len(p), 2)
        self.assertEqual(list(p[0][:10]), [0x40, 3, 0x0B, 1, 0, 0, 0, 0, 1440 >> 8, 1440 & 0xFF])
        self.assertEqual(p[1][0], 0x41)                                  # push on the last packet
        self.assertEqual(int.from_bytes(p[1][4:8], "big"), 1440)
        self.assertEqual(int.from_bytes(p[1][8:10], "big"), 360)

    def test_ddp_sequence_wraps_1_to_15(self):
        w = wled.Wled("192.0.2.20", 1)
        seqs = []
        for _ in range(16):
            w.show([0, 0, 0])
            seqs.append(wled._sock.sent[-1][1])
        self.assertEqual(seqs[:15], list(range(1, 16)))
        self.assertEqual(seqs[15], 1)

    def test_full_buffer_drops(self):
        w = wled.Wled("192.0.2.20", 1)
        wled._sock.fail = BlockingIOError()
        self.assertFalse(w.show([0, 0, 0]))

    async def test_json_api(self):
        calls = []

        def http(method, url, body):
            calls.append((method, url, body))
            return {"on": False, "bri": 128}
        w = wled.Wled("192.0.2.20", 10, http=http)
        st = await w.status()
        self.assertEqual((st.on, st.brightness), (False, 50))
        snap = await w.prepare()
        self.assertEqual(calls[-1], ("POST", "http://192.0.2.20/json/state", {"on": True}))
        await w.restore(snap)
        self.assertEqual(calls[-1][2], {"on": False})
        self.assertEqual((w.caps.restore, w.caps.keepalive_s), ("self", 2.5))

    async def test_json_api_failure_is_none(self):
        def http(method, url, body):
            raise OSError("unreachable")
        self.assertIsNone(await wled.Wled("192.0.2.20", 10, http=http).status())


if __name__ == "__main__":
    unittest.main()

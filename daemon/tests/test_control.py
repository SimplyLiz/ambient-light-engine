"""HTTP control plane: routes against a daemon with fake sockets (no lamps), and one real loopback
request through the asyncio HTTP server (auth, JSON, errors)."""
import asyncio
import json
import unittest

import ambientlightengine.drivers.govee as govee
from ambientlightengine.config import parse
from ambientlightengine.control import ControlServer, HttpError
from ambientlightengine.host import Daemon
from tests.test_light import FakeSock
from tests.test_session import FakeHub

RAW = {"devices": [
    {"id": "left", "driver": "govee", "host": "192.0.2.10", "placement": {"side": "l"},
     "calibration": {"curve": 1.4, "floor": 0.04, "tau": 0.1}},
    {"id": "right", "driver": "govee", "host": "192.0.2.11", "placement": {"side": "r"}},
    {"id": "strip", "driver": "wled", "host": "192.0.2.20", "leds": 30}],
    "session": {"warmup": 0.0}, "state_file": None}


def daemon():
    raw = dict(RAW)
    c = parse({k: v for k, v in raw.items() if k != "state_file"})
    c.govee_command_gap = 0.0
    d = Daemon(c, hub=FakeHub({"onOff": 1, "brightness": 70, "color": {"r": 5, "g": 6, "b": 7},
                               "colorTemInKelvin": 0}))
    d.session.state_file = None
    for spec in d.session.devices.values():
        spec.driver.warmup = 0.0
        if hasattr(spec.driver, "http"):
            spec.driver.http = lambda m, u, b: {"on": True, "bri": 255}
    return d


class ApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.orig, govee._sock = govee._sock, FakeSock()
        self.d = daemon()
        self.api = self.d.api

    async def asyncTearDown(self):
        await self.d.session.close()
        govee._sock = self.orig

    async def call(self, method, path, body=None):
        return await self.api.handle(method, path, body)

    async def test_status_and_devices(self):
        st = await self.call("GET", "/api/status")
        self.assertEqual(set(st["devices"]), {"left", "right", "strip"})
        self.assertEqual(st["devices"]["left"]["tone"], {"curve": 1.4, "floor": 0.04, "tau": 0.1})
        self.assertEqual(st["devices"]["strip"]["caps"]["kind"], "wled")
        self.assertIn("alp", await self.call("GET", "/health"))
        self.assertEqual((await self.call("GET", "/api/devices/left"))["state"], "idle")
        self.assertIn("ambient", (await self.call("GET", "/api/effects"))["effects"])

    async def test_effect_lifecycle(self):
        await self.call("POST", "/api/effects/ambient", {"devices": ["left", "right"], "base": 60})
        self.assertEqual((await self.call("GET", "/api/devices/left"))["state"], "preparing")
        await asyncio.sleep(0.05)
        left = await self.call("GET", "/api/devices/left")
        self.assertEqual((left["state"], left["effect"], left["base"]), ("streaming", "ambient", 60))
        self.assertIs(self.d.session.rt.owner("left"), self.d.session.rt.owner("right"))
        await self.call("POST", "/api/devices/left", {"base": 30})
        self.assertEqual(self.d.session.rt.owner("left").devices["left"].brightness, 0.3)
        await self.call("POST", "/api/devices/left", {"effect": "fire"})
        self.assertEqual(self.d.session.running("left"), "fire")
        self.assertEqual(self.d.session.base("left"), 30)
        await self.call("POST", "/api/stop", {})
        self.assertIsNone(self.d.session.running("right"))

    async def test_on_off_and_commands(self):
        await self.call("POST", "/api/devices/left", {"on": False})
        self.assertEqual(json.loads(govee._sock.sent[-1])["msg"], {"cmd": "turn", "data": {"value": 0}})
        await self.call("POST", "/api/devices/left", {"color": [1, 2, 3]})
        await self.call("POST", "/api/devices/strip", {"on": True})

    async def test_ambient_tuning(self):
        st = await self.call("POST", "/api/ambient", {"profile": "cinema", "curve": "srgb", "tau": 0.13})
        self.assertEqual((st["tuning"]["name"], st["curve"], st["tau"]), ("cinema", "srgb", 0.13))
        self.assertEqual(st["lamps"]["left"], {"curve": "srgb", "floor": 0.04, "tau": 0.13})
        st = await self.call("POST", "/api/ambient", {"curve": None, "tau": None, "linear": False})
        self.assertEqual(st["lamps"]["left"]["curve"], 1.4)
        self.assertEqual(st["tuning"]["name"], "cinema*")
        for bad in ({"tau": 0.05}, {"profile": "disco"}, {"sparkle": 1}, {"curve": "gamma"}):
            with self.assertRaises(HttpError) as e:
                await self.call("POST", "/api/ambient", bad)
            self.assertEqual(e.exception.status, 400)
        self.assertEqual(self.d.session.override, {})              # invalid changes nothing
        st = await self.call("POST", "/api/ambient", {"slew": 9})
        self.assertEqual(st["tuning"]["slew"], 2.0)                 # hard limit

    async def test_errors(self):
        cases = [("GET", "/api/nope", None, 404), ("DELETE", "/api/status", None, 405),
                 ("POST", "/api/devices/ghost", {"on": True}, 404),
                 ("POST", "/api/devices/left", {"effect": "disco"}, 400),
                 ("POST", "/api/devices/left", {"base": 50}, 409),
                 ("POST", "/api/devices/left", {"on": "yes"}, 400),
                 ("POST", "/api/effects/fire", {"devices": []}, 400),
                 ("POST", "/api/devices/left", [1], 400),
                 ("POST", "/api/discover", {"timeout": 99}, 400)]
        for m, p, b, code in cases:
            with self.assertRaises(HttpError, msg=(m, p)) as e:
                await self.call(m, p, b)
            self.assertEqual(e.exception.status, code, (m, p))


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def request(self, port, raw: bytes):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(raw)
        await w.drain()
        data = await r.read()
        w.close()
        head, _, body = data.partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(body)

    async def test_http_roundtrip_with_token(self):
        d = daemon()
        srv = await ControlServer(d.api, "127.0.0.1", 0, token="secret").start()
        try:
            code, body = await self.request(srv.port, b"GET /api/status HTTP/1.1\r\nHost: x\r\n\r\n")
            self.assertEqual(code, 401)
            msg = json.dumps({"profile": "night"}).encode()
            code, body = await self.request(
                srv.port, b"POST /api/ambient HTTP/1.1\r\nAuthorization: Bearer secret\r\n"
                          b"Content-Type: application/json\r\nContent-Length: " + str(len(msg)).encode() + b"\r\n\r\n" + msg)
            self.assertEqual((code, body["tuning"]["name"]), (200, "night"))
            code, body = await self.request(
                srv.port, b"POST /api/ambient HTTP/1.1\r\nAuthorization: Bearer secret\r\nContent-Length: 3\r\n\r\n{x}")
            self.assertEqual(code, 400)
        finally:
            await srv.close()
            await d.session.close()


if __name__ == "__main__":
    unittest.main()

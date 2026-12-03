"""HTTP control plane: JSON over HTTP/1.1 on the daemon's own asyncio loop (API: daemon/README.md).

Minimal on purpose: stdlib asyncio streams, one request per connection, JSON bodies up to 64 KiB.
Optional bearer token (config control.token_file or AMBIENTLIGHTENGINE_TOKEN). Bind to localhost unless a
token is set.
"""
import asyncio
import hmac
import json
import logging
import re

from .drivers.base import Unsupported
from .engine import TONE

log = logging.getLogger("ambientlightengine.control")

MAX_BODY = 65536
REASONS = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found", 405: "Method Not Allowed",
           409: "Conflict", 413: "Payload Too Large", 500: "Internal Server Error", 501: "Not Implemented"}


class HttpError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


class Api:
    """Routes. Every handler returns a JSON-serialisable dict; errors raise HttpError."""

    def __init__(self, daemon):
        self.d = daemon

    async def handle(self, method: str, path: str, body):
        path = path.split("?", 1)[0].rstrip("/") or "/"
        routes = [
            ("GET", r"/health", self.health),
            ("GET", r"/api/status", self.status),
            ("GET", r"/api/devices", self.devices),
            ("GET", r"/api/devices/(?P<did>[^/]+)", self.device),
            ("POST", r"/api/devices/(?P<did>[^/]+)", self.device_set),
            ("GET", r"/api/effects", self.effects),
            ("POST", r"/api/effects/(?P<name>[^/]+)", self.effect_start),
            ("POST", r"/api/stop", self.stop),
            ("GET", r"/api/ambient", self.ambient_get),
            ("POST", r"/api/ambient", self.ambient_set),
            ("POST", r"/api/discover", self.discover),
        ]
        allowed = False
        for m, pattern, fn in routes:
            match = re.fullmatch(pattern, path)
            if not match:
                continue
            allowed = True
            if m == method:
                return await fn(body, **match.groupdict())
        raise HttpError(405 if allowed else 404, f"{method} {path}")

    # ------------------------------------------------------------ helpers

    def _dev(self, did: str):
        if not self.d.session.supported(did):
            raise HttpError(404, f"unknown device: {did}")
        return did

    @staticmethod
    def _obj(body) -> dict:
        if body is None:
            return {}
        if not isinstance(body, dict):
            raise HttpError(400, "body: JSON object expected")
        return dict(body)

    @staticmethod
    def _base(v, default=100) -> int:
        if v is None:
            return default
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise HttpError(400, "base: number 5..100")
        return int(v)

    # ------------------------------------------------------------ handlers

    async def health(self, body):
        return {"ok": True, "light": self.d.session.rt.stats(), "alp": self.d.receiver.stats()}

    async def status(self, body):
        s = self.d.session
        return {"ok": True, "devices": s.status(), "ambient": self.ambient_state(),
                "light": s.rt.stats(), "alp": self.d.receiver.stats(),
                "govee_status_port": bool(self.d.hub and self.d.hub.available)}

    async def devices(self, body):
        return {"devices": self.d.session.status()}

    async def device(self, body, did):
        return self.d.session.status()[self._dev(did)]

    async def device_set(self, body, did):
        """{"on": bool} | {"effect": id, "base": 5..100} | {"effect": null, "restore": bool} | {"base": n}
        | {"brightness": 1..100} | {"color": [r, g, b]} (direct commands end a running effect first)."""
        self._dev(did)
        b = self._obj(body)
        s = self.d.session
        drv = s.devices[did].driver
        try:
            if "effect" in b:
                if b["effect"] is None:
                    s.stop(did, restore=bool(b.get("restore", True)))
                else:
                    self._effect(b["effect"])
                    s.start([did], b["effect"], self._base(b.get("base"), s.base(did) or 100))
            elif "base" in b:
                if s.base(did) is None:
                    raise HttpError(409, "base: no effect running")
                s.set_base(did, self._base(b["base"]))
            if "on" in b:
                if not isinstance(b["on"], bool):
                    raise HttpError(400, "on: true or false")
                await s.turn(did, b["on"])
            if "brightness" in b:
                s.stop(did, restore=False)
                await drv.set_brightness(self._base(b["brightness"]))
            if "color" in b:
                c = b["color"]
                if not (isinstance(c, list) and len(c) == 3 and all(isinstance(x, int) and 0 <= x <= 255 for x in c)):
                    raise HttpError(400, "color: [r, g, b] 0..255")
                s.stop(did, restore=False)
                await drv.set_color(c)
        except Unsupported as e:
            raise HttpError(501, f"{did}: {e} not supported by this driver") from None
        return s.status()[did]

    def _effect(self, name):
        if name not in self.d.session.effects:
            raise HttpError(400, f"unknown effect: {name}")

    async def effects(self, body):
        return {"effects": list(self.d.session.effects)}

    async def effect_start(self, body, name):
        """{"devices": [ids], "base": 5..100}: one shared effect over all given devices (coupled)."""
        b = self._obj(body)
        self._effect(name)
        ids = b.get("devices")
        if not isinstance(ids, list) or not ids:
            raise HttpError(400, "devices: non-empty list of device ids")
        for did in ids:
            self._dev(did)
        self.d.session.start(ids, name, self._base(b.get("base")))
        return {"started": name, "devices": ids}

    async def stop(self, body):
        """{"devices": [ids] (default all), "restore": bool}."""
        b = self._obj(body)
        s = self.d.session
        ids = b.get("devices") or list(s.bases)
        for did in ids:
            self._dev(did)
            s.stop(did, restore=bool(b.get("restore", True)))
        return {"stopped": ids}

    def ambient_state(self) -> dict:
        """curve/floor/tau: live override for all (None = per lamp from config), lamps: what applies now."""
        s = self.d.session
        from .effects import PROFILES
        return {"tuning": self.d.tuning.dict(), "calibrate": s.calibrate, "profiles": list(PROFILES),
                **{k: s.override.get(k) for k in TONE},
                "lamps": {did: s.effective(did) for did in s.devices}}

    async def ambient_get(self, body):
        return self.ambient_state()

    async def ambient_set(self, body):
        """Same semantics as the reference's POST /api/ambient: {"profile": "cinema"} loads a profile,
        single stages change it ({"linear": false}), {"calibrate": false} switches white balance off,
        {"curve"|"floor"|"tau": v} overrides that value for all lamps, null gives each lamp its own back.
        Validate everything first, then change; live, not persisted."""
        b = self._obj(body)
        s = self.d.session
        calibrate = b.pop("calibrate", None)
        tone = {k: b.pop(k) for k in TONE if k in b}
        profile = b.pop("profile", None)
        try:
            tone = {k: None if v is None else TONE[k][0](v) for k, v in tone.items()}
            self.d.tuning.set(profile, **b)
        except (KeyError, TypeError, ValueError) as e:
            raise HttpError(400, f"ambient: {e}") from None
        if calibrate is not None:
            s.set_calibrate(calibrate)
        for k, v in tone.items():
            s.set_tone(k, v)
        log.info("ambient: %s%s, per-lamp except %s", self.d.tuning.name,
                 "" if s.calibrate else " (without calibration)", s.override or "nothing")
        return self.ambient_state()

    async def discover(self, body):
        """Govee multicast scan (same subnet only; needs the status port)."""
        if not self.d.hub or not self.d.hub.available:
            raise HttpError(501, "govee status port not available")
        b = self._obj(body)
        t = b.get("timeout", 2.0)
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 < t <= 10:
            raise HttpError(400, "timeout: 0..10 s")
        return {"found": await self.d.hub.scan(float(t))}


class ControlServer:
    def __init__(self, api: Api, host: str = "127.0.0.1", port: int = 8130, token: str | None = None):
        self.api, self.host, self.port, self.token = api, host, port, token
        self.server: asyncio.base_events.Server | None = None

    async def start(self):
        self.server = await asyncio.start_server(self._conn, self.host, self.port)
        self.port = self.server.sockets[0].getsockname()[1]
        log.info("control: http://%s:%d", self.host, self.port)
        return self

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def _conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        status, payload = 500, {"error": "internal"}
        try:
            status, payload = await asyncio.wait_for(self._request(reader), 10)
        except asyncio.TimeoutError:
            status, payload = 400, {"error": "timeout"}
        except Exception:  # noqa: BLE001
            log.exception("control: request failed")
        data = json.dumps(payload).encode()
        writer.write(f"HTTP/1.1 {status} {REASONS.get(status, 'Error')}\r\nContent-Type: application/json\r\n"
                     f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode() + data)
        try:
            await writer.drain()
            writer.close()
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass

    async def _request(self, reader) -> tuple[int, dict]:
        line = (await reader.readline()).decode("latin-1").strip()
        parts = line.split()
        if len(parts) != 3:
            return 400, {"error": "bad request line"}
        method, path, _ = parts
        headers = {}
        while True:
            h = (await reader.readline()).decode("latin-1")
            if h in ("\r\n", "\n", ""):
                break
            k, _, v = h.partition(":")
            headers[k.strip().lower()] = v.strip()
        if self.token:
            got = headers.get("authorization", "")
            if not hmac.compare_digest(got.encode(), f"Bearer {self.token}".encode()):
                return 401, {"error": "unauthorized"}
        n = int(headers.get("content-length") or 0)
        if n > MAX_BODY:
            return 413, {"error": "body too large"}
        body = None
        if n:
            try:
                body = json.loads((await reader.readexactly(n)).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return 400, {"error": "body: invalid JSON"}
        try:
            return 200, await self.api.handle(method.upper(), path, body)
        except HttpError as e:
            return e.status, {"error": str(e)}

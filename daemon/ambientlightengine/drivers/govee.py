"""Govee LAN driver: realtime "razer" frames plus the documented LAN commands.

Transport: unicast UDP to the lamp, port 4003. Replies (devStatus, scan) come back to port 4002 of
the requester, so status needs a local listener on 4002 (StatusHub); if another program (e.g. a Home
Assistant Govee integration) holds 4002 on the same host, status and scan are unavailable and the
driver says so (status() -> None), streaming still works.

razer (not officially documented, community reverse-engineering; our own observations on H6076):
  {"msg":{"cmd":"razer","data":{"pt":"<base64>"}}}, payload BB <lenHi> <lenLo> <cmd> <data> <xor>
  B1 01 / B1 00            realtime on / off
  BB 00 20 B0 01 N RGB*N   stretched frame: N real stripes on the H6076 (7 confirmed);
                           length byte fixed 0x20 as in other implementations
In white-temperature mode the H6076 ignores razer completely: prepare() switches to an RGB colour
first. Without frames the lamp leaves realtime after ~60 s (the engine repeats frames every 1 s).

Documented LAN commands (Govee WLAN guide, JSON shapes as used by community libraries):
  turn {"value": 0|1}, brightness {"value": 1..100},
  colorwc {"color": {"r","g","b"}, "colorTemInKelvin": 0 | K}, devStatus {}, scan (multicast
  239.255.255.250:4001, {"account_topic": "reserve"}).
Commands need ~150 ms spacing (COMMAND_GAP); the socket is non-blocking: show() never waits, a full
send buffer drops the frame (the next one is newer anyway).

Restore after realtime is UNMEASURED (measurement plan A-E not executed): whether `B1 00` alone
returns the lamp to its previous colour, brightness, white temperature or scene is unknown. The
driver therefore captures devStatus before taking the lamp and reapplies it on release, best effort.
"""
import asyncio
import base64
import json
import logging
import socket
from dataclasses import dataclass
from typing import Sequence

from .base import Capabilities, DeviceState, Driver

PORT = 4003
STATUS_PORT = 4002
SCAN_ADDR = ("239.255.255.250", 4001)
ON, OFF = [0xBB, 0, 1, 0xB1, 1], [0xBB, 0, 1, 0xB1, 0]
COMMAND_GAP = 0.15          # s between LAN commands to one lamp
STATUS_TIMEOUT = 1.0        # s to wait for a devStatus reply
FALLBACK = (255, 140, 60)   # RGB used when the lamp was in white-temperature mode or did not report

log = logging.getLogger("ambientlightengine.govee")
_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
_sock.setblocking(False)


@dataclass(frozen=True)
class Profile:
    """What is actually confirmed about a lamp model."""
    model: str
    segments: int          # real, individually visible stripes in stretched mode
    warmup: float = 1.0    # s after "realtime on" before the lamp accepts frames
    tested: bool = True


PROFILES = {
    "H6076": Profile("H6076", segments=7),
    # 13 segments inferred from the model table only; multi-colour razer never seen. Untested.
    "H607C": Profile("H607C", segments=13, tested=False),
}
DEFAULT = PROFILES["H6076"]


def packet(raw: Sequence[int]) -> bytes:
    x = 0
    for c in raw:
        x ^= c
    pt = base64.b64encode(bytes(raw) + bytes([x])).decode()
    return json.dumps({"msg": {"cmd": "razer", "data": {"pt": pt}}}).encode()


def command(cmd: str, data: dict) -> bytes:
    return json.dumps({"msg": {"cmd": cmd, "data": data}}).encode()


def parse_status(data: dict) -> DeviceState:
    c = data.get("color") or {}
    rgb = (c.get("r"), c.get("g"), c.get("b"))
    on = data.get("onOff")
    return DeviceState(on=None if on is None else bool(on), brightness=data.get("brightness"),
                       rgb=rgb if all(isinstance(v, int) for v in rgb) else None,
                       kelvin=data.get("colorTemInKelvin"))


class StatusHub(asyncio.DatagramProtocol):
    """Listener on port 4002: hands devStatus replies to the waiting driver (by source address) and
    collects scan replies. One per daemon. available=False if the port could not be bound."""

    def __init__(self):
        self.transport = None
        self.available = False
        self.waiting: dict[str, list[asyncio.Future]] = {}
        self.scans: list[dict] | None = None
        self.replies = 0

    async def bind(self, host: str = "0.0.0.0", port: int = STATUS_PORT) -> bool:
        loop = asyncio.get_running_loop()
        try:
            self.transport, _ = await loop.create_datagram_endpoint(lambda: self, local_addr=(host, port))
            self.available = True
        except OSError as e:
            log.warning("govee: status port %d not available (%s); status, guard and scan disabled", port, e)
        return self.available

    def close(self):
        if self.transport:
            self.transport.close()
        self.available = False

    def datagram_received(self, data, addr):
        try:
            msg = json.loads(data.decode("utf-8"))["msg"]
            cmd, body = msg["cmd"], msg.get("data") or {}
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return
        self.replies += 1
        if cmd == "devStatus":
            for fut in self.waiting.pop(addr[0], []):
                if not fut.done():
                    fut.set_result(body)
        elif cmd == "scan" and self.scans is not None:
            self.scans.append(body)

    async def request(self, ip: str, send, timeout: float = STATUS_TIMEOUT) -> dict | None:
        if not self.available:
            return None
        fut = asyncio.get_running_loop().create_future()
        self.waiting.setdefault(ip, []).append(fut)
        send()
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            lst = self.waiting.get(ip)
            if lst and fut in lst:
                lst.remove(fut)

    async def scan(self, timeout: float = 2.0) -> list[dict]:
        """Multicast scan. Only works within one subnet (multicast is not routed)."""
        if not self.available:
            return []
        self.scans = []
        try:
            _sock.sendto(command("scan", {"account_topic": "reserve"}), SCAN_ADDR)
        except OSError as e:
            log.warning("govee: scan not sent: %s", e)
        await asyncio.sleep(timeout)
        found, self.scans = self.scans, None
        return found


class GoveeLan(Driver):
    def __init__(self, host: str, profile: Profile = DEFAULT, hub: StatusHub | None = None,
                 command_gap: float = COMMAND_GAP):
        self.host = host
        self.ip = host            # resolved in open()
        self.profile = profile
        self.warmup = profile.warmup
        self.hub = hub
        self.command_gap = command_gap
        self.lost = False         # send error seen -> lamp may have fallen out of realtime

    @property
    def caps(self) -> Capabilities:
        return Capabilities(
            kind="govee_lan", segments=self.profile.segments, max_rate_hz=30.0, mode="stream",
            session="keepalive", keepalive_s=60.0, warmup_s=self.profile.warmup, restore="unknown",
            exclusive=True, discovery="multicast", status=bool(self.hub and self.hub.available),
            commands=("turn", "brightness", "color", "kelvin"), preconditions=("rgb_mode",),
            tested=self.profile.tested)

    # ------------------------------------------------------------ stream half (as the reference)

    def _send(self, raw) -> bool:
        return self._send_bytes(packet(raw))

    def _send_bytes(self, data: bytes) -> bool:
        try:
            _sock.sendto(data, (self.ip, PORT))
        except BlockingIOError:
            return False       # buffer full: drop the frame
        except OSError as e:
            if not self.lost:
                log.warning("govee %s: %s", self.host, e)
            self.lost = True
            return False
        return True

    def start(self):
        """Realtime on. The lamp needs ~warmup s afterwards before it accepts frames."""
        self.lost = not self._send(ON)

    def stop(self):
        """Realtime off."""
        self._send(OFF)

    def show(self, rgb: Sequence[int]) -> bool:
        """rgb: flat, bottom -> top, 3 bytes per segment. False = not sent."""
        if self.lost:          # after a network error: switch realtime on again (recovery)
            if not self._send(ON):
                return False
            self.lost = False
            log.info("govee %s: reachable again", self.host)
        return self._send([0xBB, 0, 0x20, 0xB0, 1, len(rgb) // 3, *rgb])

    # ------------------------------------------------------------ session half

    async def open(self):
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(self.host, PORT, type=socket.SOCK_DGRAM)
            self.ip = infos[0][4][0]
        except OSError as e:
            log.warning("govee %s: not resolvable (%s), using as given", self.host, e)

    def _cmd(self, cmd: str, data: dict) -> bool:
        return self._send_bytes(command(cmd, data))

    async def _gap(self):
        if self.command_gap:
            await asyncio.sleep(self.command_gap)

    async def status(self) -> DeviceState | None:
        if not self.hub:
            return None
        data = await self.hub.request(self.ip, lambda: self._cmd("devStatus", {}))
        return parse_status(data) if data is not None else None

    async def turn(self, on: bool):
        self._cmd("turn", {"value": 1 if on else 0})

    async def set_brightness(self, pct: int):
        self._cmd("brightness", {"value": max(1, min(100, int(pct)))})

    async def set_color(self, rgb: Sequence[int]):
        r, g, b = (max(0, min(255, int(v))) for v in rgb)
        self._cmd("colorwc", {"color": {"r": r, "g": g, "b": b}, "colorTemInKelvin": 0})

    async def set_kelvin(self, kelvin: int):
        self._cmd("colorwc", {"color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": int(kelvin)})

    async def prepare(self) -> dict | None:
        """Take the lamp (formerly Home Assistant's job): capture devStatus, switch on, set an RGB colour
        (its own if it reported one in RGB mode, else FALLBACK) at 100 %. Realtime follows in start()."""
        snap = await self.status()
        rgb = snap.rgb if snap and snap.rgb and not snap.kelvin else None
        await self.turn(True)
        await self._gap()
        await self.set_color(rgb or FALLBACK)
        await self._gap()
        await self.set_brightness(100)
        return snap.dict() if snap else None

    async def restore(self, snapshot: dict | None, base: int | None = None):
        """Best effort, UNMEASURED: reapply the captured state. Without a snapshot only the brightness
        goes back to the effect strength (what the reference did through Home Assistant)."""
        snap = DeviceState.from_dict(snapshot)
        if snap is None:
            if base:
                await self.set_brightness(base)
            return
        if snap.on is False:
            await self.turn(False)
            return
        if snap.kelvin:
            await self.set_kelvin(snap.kelvin)
        elif snap.rgb:
            await self.set_color(snap.rgb)
        if snap.brightness:
            await self._gap()
            await self.set_brightness(snap.brightness)

    def info(self) -> dict:
        return {"caps": self.caps.dict(), "host": self.host, "model": self.profile.model, "lost": self.lost}

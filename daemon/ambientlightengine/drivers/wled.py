"""WLED driver: realtime frames over DDP or WLED's UDP realtime protocols, commands over the JSON API.

Protocols (built from the published formats, NOT tested against a WLED device yet):
- "drgb"  UDP 21324: [2, timeout_s, r, g, b, ...], up to 490 LEDs.
- "dnrgb" UDP 21324: [4, timeout_s, start_hi, start_lo, r, g, b, ...], 489 LEDs per packet, any count.
- "ddp"   UDP 4048: 10-byte header (flags 0x40 | push on the last packet, sequence 1..15, type 0x0B
          RGB 8 bit, destination 1, offset uint32 BE in bytes, length uint16 BE), 480 LEDs per packet.
The timeout byte (drgb/dnrgb) makes WLED return to its normal mode by itself after that many seconds
without packets: restore is built in ("self"). DDP has no timeout byte; WLED uses its own realtime
timeout setting (default 2.5 s). The engine repeats unchanged frames every 1 s, inside both.
stop() sends nothing: WLED leaves realtime when the timeout runs out.
At start of realtime WLED shows black until the first frame.
"""
import asyncio
import json
import logging
import socket
import urllib.request
from typing import Sequence

from .base import Capabilities, DeviceState, Driver

REALTIME_PORT = 21324
DDP_PORT = 4048
DRGB_MAX = 490
DNRGB_CHUNK = 489
DDP_CHUNK = 480          # LEDs per DDP packet (1440 bytes)
PROTOCOLS = ("ddp", "drgb", "dnrgb")

log = logging.getLogger("ambientlightengine.wled")
_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
_sock.setblocking(False)


def drgb(rgb: Sequence[int], timeout: int) -> list[bytes]:
    return [bytes([2, timeout, *rgb])]


def dnrgb(rgb: Sequence[int], timeout: int) -> list[bytes]:
    out = []
    n = len(rgb) // 3
    for start in range(0, n, DNRGB_CHUNK):
        part = rgb[start * 3:(start + DNRGB_CHUNK) * 3]
        out.append(bytes([4, timeout, start >> 8, start & 0xFF, *part]))
    return out


def ddp(rgb: Sequence[int], seq: int) -> list[bytes]:
    out = []
    data = bytes(rgb)
    step = DDP_CHUNK * 3
    for off in range(0, max(1, len(data)), step):
        part = data[off:off + step]
        last = off + step >= len(data)
        head = bytes([0x40 | (0x01 if last else 0), seq & 0x0F, 0x0B, 0x01,
                      *off.to_bytes(4, "big"), *len(part).to_bytes(2, "big")])
        out.append(head + part)
    return out


def _http(method: str, url: str, body: dict | None, timeout: float = 2.0) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 - URL built from config host
        return json.loads(r.read() or b"{}")


class Wled(Driver):
    def __init__(self, host: str, leds: int, protocol: str = "ddp", port: int | None = None,
                 timeout: int = 2, http=_http):
        if protocol not in PROTOCOLS:
            raise ValueError(f"wled protocol: {protocol!r} (one of {', '.join(PROTOCOLS)})")
        if protocol == "drgb" and leds > DRGB_MAX:
            raise ValueError(f"wled drgb: at most {DRGB_MAX} LEDs, use dnrgb or ddp")
        self.host, self.ip = host, host
        self.leds = leds
        self.protocol = protocol
        self.port = port or (DDP_PORT if protocol == "ddp" else REALTIME_PORT)
        self.timeout = max(1, min(255, int(timeout)))
        self.http = http
        self.seq = 0
        self.warmup = 0.0

    @property
    def caps(self) -> Capabilities:
        return Capabilities(
            kind="wled", segments=self.leds, max_rate_hz=40.0, mode="stream", session="none",
            keepalive_s=2.5 if self.protocol == "ddp" else float(self.timeout), warmup_s=0.0,
            restore="self", exclusive=False, discovery="static", status=True,
            commands=("turn", "brightness", "color"), tested=False)

    def show(self, rgb: Sequence[int]) -> bool:
        if self.protocol == "ddp":
            self.seq = self.seq % 15 + 1
            packets = ddp(rgb, self.seq)
        elif self.protocol == "drgb":
            packets = drgb(rgb, self.timeout)
        else:
            packets = dnrgb(rgb, self.timeout)
        try:
            for p in packets:
                _sock.sendto(p, (self.ip, self.port))
        except BlockingIOError:
            return False
        except OSError as e:
            log.warning("wled %s: %s", self.host, e)
            return False
        return True

    async def open(self):
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(self.host, self.port, type=socket.SOCK_DGRAM)
            self.ip = infos[0][4][0]
        except OSError as e:
            log.warning("wled %s: not resolvable (%s), using as given", self.host, e)

    async def _state(self, body: dict | None = None) -> dict | None:
        url = f"http://{self.host}/json/state"
        try:
            return await asyncio.to_thread(self.http, "POST" if body else "GET", url, body)
        except Exception as e:  # noqa: BLE001 - network: report, never crash the session
            log.warning("wled %s: json api: %s", self.host, e)
            return None

    async def status(self) -> DeviceState | None:
        st = await self._state()
        if not st:
            return None
        bri = st.get("bri")
        return DeviceState(on=st.get("on"), brightness=round(bri * 100 / 255) if isinstance(bri, int) else None)

    async def turn(self, on: bool):
        await self._state({"on": bool(on)})

    async def set_brightness(self, pct: int):
        await self._state({"bri": round(max(1, min(100, int(pct))) * 255 / 100)})

    async def set_color(self, rgb: Sequence[int]):
        await self._state({"seg": [{"col": [[int(v) for v in rgb]]}]})

    async def prepare(self) -> dict | None:
        """WLED needs no mode switch; only switch it on if it is off."""
        snap = await self.status()
        if snap and snap.on is False:
            await self.turn(True)
        return snap.dict() if snap else None

    async def restore(self, snapshot: dict | None, base: int | None = None):
        """WLED returns from realtime by itself; switch it off again if it was off before."""
        snap = DeviceState.from_dict(snapshot)
        if snap and snap.on is False:
            await self.turn(False)

    def info(self) -> dict:
        return {"caps": self.caps.dict(), "host": self.host, "protocol": self.protocol}

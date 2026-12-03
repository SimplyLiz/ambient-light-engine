"""ALP v1 receiver (Ambient Light Protocol): edge colours from video apps, UDP 8131.

Wire format: docs/spec/alp-v1.md (normative; not repeated here). Receiver-side choices, all within
that spec: `t` is ignored (senders must send it, receivers may ignore it); datagrams up to
MAX_BYTES = 8192 are accepted (senders keep <= 1200); up to 64 fields per edge; unknown keys are
ignored. Per src, seq counts up, a smaller seq is stale; after stop or timeout (1000 ms of silence)
any seq is accepted. The receiver knows no lamp: it keeps the latest frame per sender, the engine
(effects.ambient) pulls it.

Who may send: only hosts from the allowlist (Allow: hostnames or addresses, re-resolved every 60 s);
without a list only private, loopback and link-local addresses. Several senders: whoever went live
first keeps the light until it stops or falls silent. A second sender never takes over a live one.
"""
import asyncio
import ipaddress
import json
import logging
import time
from dataclasses import dataclass, field

PORT = 8131
TIMEOUT = 1.0          # s of silence -> sender counts as stopped
MAX_FIELDS = 64        # per edge; more is not ambient light but abuse
MAX_BYTES = 8192
EDGES = ("l", "r", "t", "b")

log = logging.getLogger("ambientlightengine.alp")

Edges = dict[str, list[tuple[int, int, int]]]


@dataclass
class Frame:
    src: str
    seq: int
    hz: float
    edges: Edges
    pos: int | None = None


@dataclass
class Stop:
    src: str
    seq: int


def parse(data: bytes) -> Frame | Stop | None:
    """One datagram -> Frame, Stop or None (invalid, other version)."""
    if len(data) > MAX_BYTES:
        return None
    try:
        m = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(m, dict) or m.get("alp") != 1:
        return None
    src, seq = m.get("src"), m.get("seq")
    if not isinstance(src, str) or not src or len(src) > 200 or not _int(seq):
        return None
    if m.get("stop") is True:
        return Stop(src, seq)
    hz, e = m.get("hz"), m.get("edges")
    if not isinstance(hz, (int, float)) or isinstance(hz, bool) or not 0 < hz <= 120 or not isinstance(e, dict):
        return None
    edges: Edges = {}
    for k in EDGES:
        v = e.get(k)
        if v is None:
            continue
        if not isinstance(v, list) or not v or len(v) > MAX_FIELDS:
            return None
        cols = []
        for c in v:
            if not (isinstance(c, list) and len(c) == 3 and all(_int(x) and 0 <= x <= 255 for x in c)):
                return None
            cols.append((c[0], c[1], c[2]))
        edges[k] = cols
    if not edges:
        return None
    pos = m.get("pos")
    return Frame(src, seq, float(hz), edges, pos if _int(pos) else None)


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


@dataclass
class _Sender:
    seq: int = -1
    live: bool = False
    since: float = 0.0       # live since (monotonic)
    at: float = 0.0          # last datagram
    addr: str = ""
    frame: Frame | None = None
    frames: int = 0
    stale: int = 0
    live_frames: int = 0     # since the last live start (denominator: at - since)


@dataclass
class Receiver:
    """State of all senders. feed() and current() are pure except for the clock (now injectable)."""
    clock: object = time.monotonic
    allow: object = None             # addr -> bool; None = everything (tests)
    senders: dict[str, _Sender] = field(default_factory=dict)
    invalid: int = 0
    received: int = 0
    refused: int = 0

    def feed(self, data: bytes, addr: str = "", now: float | None = None):
        now = self.clock() if now is None else now
        self.received += 1
        if self.allow is not None and not self.allow(addr):
            self.refused += 1
            return
        msg = parse(data)
        if msg is None:
            self.invalid += 1
            return
        s = self.senders.get(msg.src)
        if s is None:
            if len(self.senders) >= 32:      # drop forgotten senders before a new one comes in
                self._forget(now)
            s = self.senders.setdefault(msg.src, _Sender())
        alive = s.live and now - s.at <= TIMEOUT
        if alive and msg.seq <= s.seq:
            s.stale += 1
            return
        s.seq, s.at, s.addr = msg.seq, now, addr
        if isinstance(msg, Stop):
            if s.live:
                log.info("ALP %s (%s): stop", msg.src, addr)
            s.live, s.frame = False, None
            return
        if not alive:
            s.since = now
            s.live_frames = 0
            log.info("ALP %s (%s): live, %g Hz, edges %s", msg.src, addr, msg.hz,
                     " ".join(f"{k}{len(v)}" for k, v in msg.edges.items()))
        s.live, s.frame = True, msg
        s.frames += 1
        s.live_frames += 1

    def current(self, now: float | None = None) -> Frame | None:
        """The frame of the sender that has been live longest; None if none is live."""
        now = self.clock() if now is None else now
        best = None
        for s in self.senders.values():
            if s.live and now - s.at > TIMEOUT:
                log.info("ALP %s: timeout", s.frame.src if s.frame else "?")
                s.live, s.frame = False, None
            if s.live and (best is None or s.since < best.since):
                best = s
        return best.frame if best else None

    def _forget(self, now: float):
        for k in [k for k, s in self.senders.items() if now - s.at > 60]:
            del self.senders[k]

    def stats(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        cur = self.current(now)
        return {
            "port": PORT, "received": self.received, "invalid": self.invalid, "refused": self.refused,
            "active": cur.src if cur else None,
            "senders": {k: {"live": s.live, "addr": s.addr, "frames": s.frames, "stale": s.stale,
                            "age": round(now - s.at, 1), "hz": s.frame.hz if s.frame else None,
                            "live_s": round(s.at - s.since, 2) if s.live else None,
                            "fps_received": round((s.live_frames - 1) / (s.at - s.since), 2)
                            if s.live and s.at > s.since else None} for k, s in self.senders.items()},
        }


class Allow:
    """Sender allowlist by source address. hosts: hostnames or addresses; refresh() re-resolves
    them (DHCP may reassign). Empty list: only private, loopback and link-local addresses."""

    def __init__(self, hosts=()):
        self.hosts = [str(h) for h in hosts]
        self.addrs: set[str] = set()

    def __call__(self, addr: str) -> bool:
        if not self.hosts:
            try:
                ip = ipaddress.ip_address(addr)
            except ValueError:
                return False
            return ip.is_private or ip.is_loopback or ip.is_link_local
        return addr in self.addrs

    async def refresh(self):
        loop = asyncio.get_running_loop()
        found = set()
        for h in self.hosts:
            try:
                for info in await loop.getaddrinfo(h, None, type=2):   # SOCK_DGRAM
                    found.add(info[4][0])
            except OSError as e:
                log.warning("ALP: sender %s not resolvable: %s", h, e)
        if found or not self.addrs:      # a DNS outage keeps the last allowlist
            self.addrs = found

    async def run(self, every: float = 60.0):
        while self.hosts:
            await self.refresh()
            await asyncio.sleep(every)


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, receiver: Receiver):
        self.receiver = receiver

    def datagram_received(self, data, addr):
        try:
            self.receiver.feed(data, addr[0])
        except Exception:  # noqa: BLE001 - a broken datagram must never end reception
            log.exception("ALP: datagram dropped")


async def listen(receiver: Receiver, host: str = "0.0.0.0", port: int = PORT):
    """Starts UDP reception; returns the transport (close() ends it)."""
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(lambda: _Protocol(receiver), local_addr=(host, port))
    log.info("ALP: listening on UDP %d", port)
    return transport

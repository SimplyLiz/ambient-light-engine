"""Driver interface: how the engine reaches a lamp (docs/spec/engine.md "Driver capability model").

A driver has two halves:

- Stream half, synchronous and non-blocking, called from the engine clock (Runtime):
  start() enters realtime mode, show(rgb) sends one frame (flat RGB8, bottom -> top, 3 bytes per
  segment; returns False if the frame was not sent), stop() leaves realtime mode. `warmup` is the time
  in seconds after start() before the lamp accepts frames. These must never block or wait.
- Session half, asynchronous, called by the session manager (never from the clock):
  open()/close() (connection/handshake; a DTLS session for Hue Entertainment goes here), prepare()
  (take the lamp: capture its state, switch it on, bring it into the mode realtime needs; returns a
  JSON-serialisable snapshot or None), restore(snapshot, base) (best effort: put the captured
  state back), status(), turn(), set_brightness(), set_color().

Capabilities say what the engine may expect; anything a driver cannot do raises Unsupported.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Sequence


class Unsupported(Exception):
    """The driver (or this model) cannot do that."""


@dataclass(frozen=True)
class Capabilities:
    kind: str                     # driver id, e.g. "govee_lan", "wled", later "hue_entertainment"
    segments: int                 # individually addressable zones the engine samples
    max_rate_hz: float            # highest useful frame rate to this device
    mode: str = "stream"          # "stream" (many colours per frame) | "command" (one colour, slow)
    session: str = "none"         # "none" | "keepalive" (falls back without frames) | "handshake" (e.g. DTLS)
    keepalive_s: float | None = None   # device leaves realtime after this much silence (None = never/unknown)
    warmup_s: float = 0.0         # after start(), before frames are accepted
    restore: str = "unknown"      # "self" (device returns on its own) | "device_reports" (state readable,
                                  # engine reapplies) | "none" | "unknown" (unmeasured)
    exclusive: bool = False       # realtime fights other controllers / locks the device
    group: str | None = None      # exclusive group: devices sharing one session (e.g. one Hue area)
    discovery: str = "static"     # "multicast" | "mdns" | "static"
    status: bool = False          # can report on/off (used for guard and resume)
    commands: tuple[str, ...] = ()    # supported direct commands: turn, brightness, color, kelvin
    preconditions: tuple[str, ...] = ()   # e.g. "rgb_mode", "entertainment_config", "pairing"
    tested: bool = True           # profile verified on real hardware

    def dict(self) -> dict:
        return asdict(self)


@dataclass
class DeviceState:
    """What a device reports about itself (None fields = not reported)."""
    on: bool | None = None
    brightness: int | None = None          # percent 1..100
    rgb: tuple[int, int, int] | None = None
    kelvin: int | None = None              # > 0: white-temperature mode
    extra: dict = field(default_factory=dict)

    def dict(self) -> dict:
        d = asdict(self)
        d["rgb"] = list(self.rgb) if self.rgb else None
        return d

    @classmethod
    def from_dict(cls, d: dict | None) -> "DeviceState | None":
        if not isinstance(d, dict):
            return None
        rgb = d.get("rgb")
        return cls(d.get("on"), d.get("brightness"), tuple(rgb) if rgb else None, d.get("kelvin"),
                   d.get("extra") or {})


class Driver:
    warmup: float = 0.0

    @property
    def caps(self) -> Capabilities:
        raise NotImplementedError

    # stream half (sync, non-blocking)
    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def show(self, rgb: Sequence[int]) -> bool:
        raise NotImplementedError

    # session half (async)
    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def prepare(self) -> dict | None:
        return None

    async def restore(self, snapshot: dict | None, base: int | None = None) -> None:
        pass

    async def status(self) -> DeviceState | None:
        return None

    async def turn(self, on: bool) -> None:
        raise Unsupported("turn")

    async def set_brightness(self, pct: int) -> None:
        raise Unsupported("brightness")

    async def set_color(self, rgb: Sequence[int]) -> None:
        raise Unsupported("color")

    def info(self) -> dict:
        return {"caps": self.caps.dict()}

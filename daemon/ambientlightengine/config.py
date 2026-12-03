"""Configuration (YAML). Example with every key: examples/config.example.yaml.

Structural errors (unknown driver, missing host, duplicate id, unknown model) raise ConfigError.
Calibration values outside their limits behave as in the reference: logged, then the default
(engine.placement.tone), never below the hard limits.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .drivers import DRIVERS, GOVEE_PROFILES
from .drivers.wled import PROTOCOLS
from .effects import PROFILES

ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SIDES = ("l", "r", None)


class ConfigError(ValueError):
    pass


@dataclass
class DeviceConfig:
    id: str
    driver: str
    host: str
    name: str = ""
    model: str = "H6076"            # govee
    protocol: str = "ddp"           # wled
    leds: int = 0                   # wled
    port: int | None = None         # wled
    timeout: int = 2                # wled realtime timeout byte
    placement: dict = field(default_factory=dict)   # side, reverse, gain, curve, floor, tau


@dataclass
class Config:
    devices: list[DeviceConfig] = field(default_factory=list)
    fps: float = 20
    state_file: str = "state/state.json"
    control_host: str = "127.0.0.1"
    control_port: int = 8130
    control_token: str | None = None
    alp_host: str = "0.0.0.0"
    alp_port: int = 8131
    alp_senders: list[str] = field(default_factory=list)
    alp_profile: str = "baseline"
    govee_status_host: str = "0.0.0.0"
    govee_status_port: int = 4002
    govee_command_gap: float = 0.15
    session_grace: float = 4.0
    session_warmup: float = 1.0
    session_status_poll: float = 5.0
    session_resume_wait: float = 10.0
    session_resume_without_status: bool = False
    stripes: dict = field(default_factory=dict)
    base_dir: Path = field(default_factory=Path.cwd)

    def path(self, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else self.base_dir / q


def _section(raw: dict, key: str) -> dict:
    v = raw.get(key) or {}
    if not isinstance(v, dict):
        raise ConfigError(f"{key}: expected a mapping")
    return v


def _rgb_list(name: str, v) -> list[list[int]]:
    if not isinstance(v, list) or not v or not all(
            isinstance(c, list) and len(c) == 3 and all(isinstance(x, int) and 0 <= x <= 255 for x in c) for c in v):
        raise ConfigError(f"effects.stripes.{name}: list of [r, g, b] 0..255")
    return v


def _device(i: int, d) -> DeviceConfig:
    if not isinstance(d, dict):
        raise ConfigError(f"devices[{i}]: expected a mapping")
    did = d.get("id")
    if not isinstance(did, str) or not ID.match(did):
        raise ConfigError(f"devices[{i}].id: lowercase letters, digits, - and _ (got {did!r})")
    drv = d.get("driver")
    if drv not in DRIVERS:
        raise ConfigError(f"{did}.driver: one of {', '.join(DRIVERS)} (got {drv!r})")
    host = d.get("host")
    if not isinstance(host, str) or not host.strip():
        raise ConfigError(f"{did}.host: required")
    place = dict(_section(d, "placement"))
    if place.get("side") not in SIDES:
        raise ConfigError(f"{did}.placement.side: l, r or empty")
    gain = place.get("gain")
    if gain is not None and not (isinstance(gain, list) and len(gain) == 3
                                 and all(isinstance(g, (int, float)) and not isinstance(g, bool) for g in gain)):
        raise ConfigError(f"{did}.placement.gain: [r, g, b], each 0..1")
    cal = _section(d, "calibration")
    unknown = set(cal) - {"curve", "floor", "tau", "gain"}
    if unknown:
        raise ConfigError(f"{did}.calibration: unknown {', '.join(sorted(unknown))} (gamma is not configurable)")
    place.update(cal)
    dc = DeviceConfig(id=did, driver=drv, host=host.strip(), name=str(d.get("name") or did), placement=place)
    if drv == "govee":
        dc.model = str(d.get("model") or "H6076").upper()
        if dc.model not in GOVEE_PROFILES:
            raise ConfigError(f"{did}.model: one of {', '.join(GOVEE_PROFILES)} (got {dc.model!r})")
    else:
        dc.protocol = d.get("protocol") or "ddp"
        if dc.protocol not in PROTOCOLS:
            raise ConfigError(f"{did}.protocol: one of {', '.join(PROTOCOLS)}")
        leds = d.get("leds")
        if not isinstance(leds, int) or not 1 <= leds <= 4096:
            raise ConfigError(f"{did}.leds: 1..4096 (number of LEDs the engine samples)")
        dc.leds = leds
        dc.port = d.get("port")
        dc.timeout = int(d.get("timeout", 2))
    return dc


def parse(raw: dict | None, base_dir: Path | None = None) -> Config:
    raw = {} if raw is None else raw
    if not isinstance(raw, dict):
        raise ConfigError("top level: expected a mapping")
    c = Config(base_dir=base_dir or Path.cwd())
    devs = [] if raw.get("devices") is None else raw["devices"]
    if not isinstance(devs, list):
        raise ConfigError("devices: expected a list")
    c.devices = [_device(i, d) for i, d in enumerate(devs)]
    ids = [d.id for d in c.devices]
    if len(ids) != len(set(ids)):
        raise ConfigError("devices: duplicate id")
    c.fps = float(raw.get("fps", c.fps))
    if not 1 <= c.fps <= 60:
        raise ConfigError("fps: 1..60")
    c.state_file = str(raw.get("state_file", c.state_file))
    ctl = _section(raw, "control")
    c.control_host = str(ctl.get("host", c.control_host))
    c.control_port = int(ctl.get("port", c.control_port))
    token_file = ctl.get("token_file")
    c.control_token = os.environ.get("AMBIENTLIGHTENGINE_TOKEN") or (
        c.path(token_file).read_text().strip() if token_file else None) or None
    alp = _section(raw, "alp")
    c.alp_host = str(alp.get("host", c.alp_host))
    c.alp_port = int(alp.get("port", c.alp_port))
    senders = alp.get("senders") or []
    if not isinstance(senders, list):
        raise ConfigError("alp.senders: list of hostnames or addresses")
    c.alp_senders = [str(s) for s in senders]
    c.alp_profile = str(alp.get("profile", c.alp_profile))
    if c.alp_profile not in PROFILES:
        raise ConfigError(f"alp.profile: one of {', '.join(PROFILES)}")
    gv = _section(raw, "govee")
    c.govee_status_host = str(gv.get("status_host", c.govee_status_host))
    c.govee_status_port = int(gv.get("status_port", c.govee_status_port))
    c.govee_command_gap = float(gv.get("command_gap", c.govee_command_gap))
    ss = _section(raw, "session")
    c.session_grace = float(ss.get("grace", c.session_grace))
    c.session_warmup = float(ss.get("warmup", c.session_warmup))
    c.session_status_poll = float(ss.get("status_poll", c.session_status_poll))
    c.session_resume_wait = float(ss.get("resume_wait", c.session_resume_wait))
    c.session_resume_without_status = bool(ss.get("resume_without_status", False))
    stripes = _section(_section(raw, "effects"), "stripes")
    c.stripes = {}
    for k, v in stripes.items():
        if not isinstance(k, str) or not ID.match(k) or k in ("ambient", "fire"):
            raise ConfigError(f"effects.stripes: invalid id {k!r}")
        c.stripes[k] = _rgb_list(k, v)
    return c


def load(path: str | Path) -> Config:
    p = Path(path)
    try:
        raw = yaml.safe_load(p.read_text())
    except yaml.YAMLError as e:
        raise ConfigError(f"{p}: {e}") from None
    return parse(raw, p.resolve().parent)

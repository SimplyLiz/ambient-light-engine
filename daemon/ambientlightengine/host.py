"""Daemon host: wires config, drivers, sources, engine, session and control plane on one asyncio loop.

    python -m ambientlightengine --config config.yaml
"""
import argparse
import asyncio
import logging
import signal
import sys

from . import config as cfg
from .control import Api, ControlServer
from .drivers import GOVEE_PROFILES, GoveeLan, StatusHub, Wled
from .effects import Tuning, registry
from .engine import Runtime
from .session import DeviceSpec, SessionManager
from .sources import Allow, Receiver, listen

log = logging.getLogger("ambientlightengine")


def build_driver(d: cfg.DeviceConfig, c: cfg.Config, hub: StatusHub | None):
    if d.driver == "govee":
        prof = GOVEE_PROFILES[d.model]
        if not prof.tested:
            log.warning("%s: model %s is documented but untested", d.id, d.model)
        return GoveeLan(d.host, prof, hub=hub, command_gap=c.govee_command_gap)
    return Wled(d.host, d.leds, protocol=d.protocol, port=d.port, timeout=d.timeout)


class Daemon:
    def __init__(self, c: cfg.Config, hub: StatusHub | None = None, receiver: Receiver | None = None):
        self.config = c
        self.hub = hub if hub is not None else (StatusHub() if any(d.driver == "govee" for d in c.devices) else None)
        self.receiver = receiver or Receiver()
        self.allow = Allow(c.alp_senders)
        self.receiver.allow = self.allow
        self.tuning = Tuning().set(c.alp_profile)
        specs = {d.id: DeviceSpec(d.id, build_driver(d, c, self.hub), d.placement, d.name) for d in c.devices}
        self.session = SessionManager(
            specs, registry(self.receiver, self.tuning, c.stripes), Runtime(c.fps),
            state_file=c.path(c.state_file), grace=c.session_grace, warmup=c.session_warmup,
            status_poll=c.session_status_poll, resume_without_status=c.session_resume_without_status)
        self.api = Api(self)
        self.control: ControlServer | None = None
        self.alp_transport = None
        self.tasks: list[asyncio.Task] = []

    async def start(self, network: bool = True):
        c = self.config
        if network:
            if self.hub is not None:
                await self.hub.bind(c.govee_status_host, c.govee_status_port)
            self.alp_transport = await listen(self.receiver, c.alp_host, c.alp_port)
            if self.allow.hosts:
                self.tasks.append(asyncio.create_task(self.allow.run()))
        for spec in self.session.devices.values():
            if spec.driver.caps.session != "handshake":
                await spec.driver.open()
        if c.control_token is None and c.control_host not in ("127.0.0.1", "::1", "localhost"):
            log.warning("control: listening on %s without a token", c.control_host)
        self.control = await ControlServer(self.api, c.control_host, c.control_port, c.control_token).start()
        self.tasks.append(asyncio.create_task(self.session.resume(c.session_resume_wait)))
        return self

    async def close(self):
        for t in self.tasks:
            t.cancel()
        if self.control:
            await self.control.close()
        await self.session.close()
        if self.alp_transport:
            self.alp_transport.close()
        if self.hub:
            self.hub.close()


async def run(c: cfg.Config):
    d = await Daemon(c).start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    await stop.wait()
    log.info("shutting down")
    await d.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ambientlightengine", description="AmbientLightEngine reference daemon")
    ap.add_argument("--config", "-c", default="config.yaml")
    ap.add_argument("--log-level", default="INFO")
    ap.add_argument("--check", action="store_true", help="validate the config and exit")
    a = ap.parse_args(argv)
    logging.basicConfig(level=a.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        c = cfg.load(a.config)
    except (OSError, cfg.ConfigError) as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    if a.check:
        print(f"ok: {len(c.devices)} devices, control {c.control_host}:{c.control_port}, ALP {c.alp_port}")
        return 0
    asyncio.run(run(c))
    return 0

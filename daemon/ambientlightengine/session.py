"""Session manager: which lamp shows which effect, and taking/releasing lamps (docs/spec/engine.md
"Session lifecycle"). Replaces the reference's Home Assistant binding: the driver takes the lamp
itself (devStatus snapshot, turn on, RGB mode, 100 %), a status poll replaces the HA state guard,
a local state file replaces HA-based resume.

Lifecycle per device:
  idle --start--> preparing (driver.prepare, then WARMUP s) --> streaming (Runtime.play; driver.start,
  driver warm-up, frames) --release--> idle.
Release reasons: stop (user), guard (lamp reported off after GRACE), error (effect/driver failed),
cancel (clock cancelled), shutdown. stop/error/cancel/shutdown restore the captured state (best
effort, UNMEASURED); guard does not (the lamp is off). stop with restore=False leaves the lamp to the
caller (no realtime-off, no restore), e.g. for a direct command right after.
Switching a streaming lamp to another effect is a takeover: no prepare, no restart, smooth.
Lamps started together share ONE effect object (coupled: one fire over two lamps).
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from .drivers.base import DeviceState, Driver
from .engine import Device, Runtime, points, tone

log = logging.getLogger("ambientlightengine.session")

GRACE = 4.0         # s after start before "lamp reports off" counts as a release
WARMUP = 1.0        # s between taking the lamp (commands) and realtime on
STATUS_POLL = 5.0   # s between status polls of streaming lamps
RESTORE_TIMEOUT = 3.0   # s for best-effort restores at shutdown
STATE_VERSION = 1


@dataclass
class DeviceSpec:
    id: str
    driver: Driver
    placement: dict = field(default_factory=dict)   # side, reverse, gain, curve, floor, tau
    name: str = ""


class SessionManager:
    def __init__(self, devices: dict[str, DeviceSpec], effects: dict, runtime: Runtime | None = None,
                 state_file: Path | None = None, fps: float = 20, grace: float = GRACE,
                 warmup: float = WARMUP, status_poll: float = STATUS_POLL,
                 resume_without_status: bool = False):
        self.devices = devices
        self.effects = effects
        self.rt = runtime or Runtime(fps)
        self.state_file = state_file    # running effects across restarts (resume()), None = do not remember
        self.grace, self.warmup, self.status_poll = grace, warmup, status_poll
        self.resume_without_status = resume_without_status
        self.names: dict[str, str] = {}       # id -> effect id, while bases[id] is set
        self.bases: dict[str, int] = {}       # running or preparing; strength 5..100 %
        self.pending: dict[str, tuple[str, object]] = {}   # id -> (effect id, start token)
        self.started: dict[str, float] = {}
        self.snapshots: dict[str, dict | None] = {}        # state captured before taking the lamp
        self.health: dict[str, DeviceState] = {}           # last status reported while streaming
        self.seen: dict[str, float] = {}
        self.missed: dict[str, int] = {}
        self.tasks: set[asyncio.Task] = set()
        self.poller: asyncio.Task | None = None
        self.calibrate = True    # placement gain on/off for A/B
        # curve, floor and tau come per lamp from placement (effective()); override replaces them live
        # for all lamps (A/B); a missing key = the lamp's own value. Not persisted.
        self.override: dict = {}
        self._closing = False

    # ------------------------------------------------------------ queries

    def supported(self, did: str) -> bool:
        return did in self.devices

    def running(self, did: str) -> str | None:
        if did in self.pending:
            return self.pending[did][0]
        b = self.rt.owner(did)
        return b.name if b else None

    def base(self, did: str) -> int | None:
        return self.bases.get(did)

    def effective(self, did: str) -> dict:
        """{curve, floor, tau} for a device: the live override, else placement, else the TONE default."""
        return {**tone(did, self.devices[did].placement if did in self.devices else {}), **self.override}

    # ------------------------------------------------------------ start / stop

    def set_base(self, did: str, base: int):
        if did in self.bases:
            self.bases[did] = base = max(5, min(100, base))
            if b := self.rt.owner(did):
                b.devices[did].brightness = base / 100
            self._save()

    def start(self, ids, name: str, base: int):
        ids = [d for d in ids if self.supported(d)]
        if not ids:
            return
        if name not in self.effects:
            raise KeyError(f"unknown effect: {name}")
        base = max(5, min(100, base))
        effect = self.effects[name]()
        for d in ids:
            self.bases[d] = base
            self.names[d] = name
        cold = [d for d in ids if not self.rt.owner(d)]   # not in realtime yet
        if not cold:
            for d in ids:
                self.pending.pop(d, None)
            self._play(name, effect, ids)
        else:
            tok = object()
            for d in ids:
                self.pending[d] = (name, tok)
            for d in cold:
                self.started[d] = time.monotonic()
            self._spawn(self._prepare(name, effect, ids, cold, tok))
        self._save()
        self._ensure_poller()
        log.info("effect %s on: %s (%d %%)", name, ", ".join(ids), base)

    async def _prepare(self, name, effect, ids, cold, tok):
        await asyncio.gather(*(self._take(d) for d in cold))
        self._save()                                  # persist the captured pre-take state
        await asyncio.sleep(self.warmup)
        mine = [d for d in ids if self.pending.get(d, (None, None))[1] is tok]
        for d in mine:
            del self.pending[d]
        if mine:
            self._play(name, effect, mine)

    async def _take(self, did: str):
        drv = self.devices[did].driver
        try:
            if drv.caps.session == "handshake":
                await drv.open()
            snap = await drv.prepare()
            if self.snapshots.get(did) is None:      # keep the earliest (true pre-take) state
                self.snapshots[did] = snap
        except Exception as e:  # noqa: BLE001 - without the mode switch the lamp may show nothing; try anyway
            log.warning("effect %s: taking the lamp failed: %s", did, e)

    def _play(self, name, effect, ids):
        devs = {}
        for did in ids:
            spec = self.devices[did]
            place = spec.placement or {}
            devs[did] = d = Device(spec.driver, points(spec.driver.caps.segments, place),
                                   brightness=self.bases[did] / 100, gain=place.get("gain") or (1, 1, 1))
            d.calibrate = self.calibrate
            self._tone_device(d, did)
        self.rt.play(name, effect, devs, guard=self._alive, on_release=self._released)

    def stop(self, did: str, restore: bool = True) -> int | None:
        """Ends the effect on a device; returns its strength. restore=False: the caller takes the lamp
        over right away (no realtime-off, no restore, so nothing flashes in between)."""
        base = self.bases.pop(did, None)
        self.names.pop(did, None)
        self.pending.pop(did, None)
        self.started.pop(did, None)
        self.rt.release(did, "stop", restore)
        snap = self.snapshots.pop(did, None)
        if base is None:
            return None
        if restore and not self._closing:
            self._spawn(self._restore(did, snap, base))
        self._save()
        log.info("effect off: %s", did)
        return base

    def _released(self, did: str, reason: str):
        """Release that did not come from stop(): lamp off, error, cancel, shutdown."""
        if reason == "stop":
            return
        base = self.bases.pop(did, None)
        self.names.pop(did, None)
        self.started.pop(did, None)
        snap = self.snapshots.pop(did, None)
        self._save()
        log.info("effect off (%s): %s", reason, did)
        if reason in ("error", "cancel") and base and not self._closing:
            self._spawn(self._restore(did, snap, base))

    async def _restore(self, did: str, snap: dict | None, base: int | None):
        drv = self.devices[did].driver
        try:
            await drv.restore(snap, base)
            if drv.caps.session == "handshake":
                await drv.close()
        except Exception as e:  # noqa: BLE001 - best effort
            log.warning("effect %s: restore failed: %s", did, e)

    async def turn(self, did: str, on: bool):
        """Direct on/off. A running effect ends first without restore (the command decides)."""
        self.stop(did, restore=False)
        await self.devices[did].driver.turn(on)

    # ------------------------------------------------------------ tuning

    def set_calibrate(self, on: bool):
        self.calibrate = bool(on)
        for d in self.bases:
            if b := self.rt.owner(d):
                b.devices[d].calibrate = self.calibrate

    def set_tone(self, key: str, v):
        """Live override for all lamps (A/B); None gives each lamp its placement value back."""
        from .engine import TONE
        parse, _ = TONE[key]
        if v is None:
            self.override.pop(key, None)
        else:
            self.override[key] = parse(v)
        for d in self.bases:
            if b := self.rt.owner(d):
                self._tone_device(b.devices[d], d)

    def set_curve(self, v):
        self.set_tone("curve", v)

    def set_floor(self, v):
        self.set_tone("floor", v)

    def _tone_device(self, d: Device, did: str):
        t = self.effective(did)
        d.curve, d.floor, d.tau = t["curve"], t["floor"], t["tau"]

    # ------------------------------------------------------------ guard (device health)

    def _alive(self, did: str) -> bool:
        """False once the lamp reported itself off after GRACE (switched off by its user). No reply is
        NOT a release: over UDP silence cannot be told apart from a busy status port."""
        st = self.health.get(did)
        if st is None or st.on is not False:
            return True
        return time.monotonic() - self.started.get(did, 0) <= self.grace

    def _ensure_poller(self):
        if not any(self.devices[d].driver.caps.status for d in self.bases):
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        if not self.poller or self.poller.done():
            self.poller = asyncio.create_task(self._poll())

    async def _poll(self):
        while self.bases and not self._closing:
            await asyncio.sleep(self.status_poll)
            for did in [d for d in self.bases if self.rt.owner(d)]:
                drv = self.devices[did].driver
                if not drv.caps.status:
                    continue
                try:
                    st = await drv.status()
                except Exception:  # noqa: BLE001
                    st = None
                if st is None:
                    self.missed[did] = self.missed.get(did, 0) + 1
                else:
                    self.health[did], self.seen[did], self.missed[did] = st, time.monotonic(), 0

    # ------------------------------------------------------------ persistence and resume

    def _save(self):
        if not self.state_file or self._closing:
            return
        data = {"version": STATE_VERSION,
                "devices": {d: {"effect": self.names[d], "base": b, "snapshot": self.snapshots.get(d)}
                            for d, b in self.bases.items() if d in self.names}}
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1))
            tmp.replace(self.state_file)
        except OSError as e:
            log.warning("state: %s not written: %s", self.state_file, e)

    def _load(self) -> dict:
        if not self.state_file or not self.state_file.exists():
            return {}
        try:
            data = json.loads(self.state_file.read_text())
        except (OSError, ValueError) as e:
            log.warning("state: %s unreadable: %s", self.state_file, e)
            return {}
        devs = data.get("devices") if isinstance(data, dict) else None
        return devs if isinstance(devs, dict) else {}

    async def _reported_on(self, did: str, wait: float) -> bool | None:
        drv = self.devices[did].driver
        if not drv.caps.status:
            return None
        t0 = time.monotonic()
        while True:
            try:
                st = await drv.status()
            except Exception:  # noqa: BLE001
                st = None
            if st is not None:
                return st.on
            if time.monotonic() - t0 >= wait:
                return None
            await asyncio.sleep(min(0.5, wait))

    async def resume(self, wait: float = 10.0):
        """After start: effects that ran before the restart come back, but only on lamps that report
        themselves on (switched off by hand stays off). A lamp that cannot report (no status
        capability or no reply within wait s) resumes only with resume_without_status."""
        saved = self._load()
        groups: dict[tuple[str, int], list[str]] = {}
        checks = {}
        for did, v in saved.items():
            name, base = (v or {}).get("effect"), (v or {}).get("base")
            if name in self.effects and isinstance(base, int) and self.supported(did):
                checks[did] = (name, base, (v or {}).get("snapshot"))
            else:
                log.info("effect %s not resumed on %s (unknown effect or device)", name, did)
        states = await asyncio.gather(*(self._reported_on(d, wait) for d in checks))
        for (did, (name, base, snap)), on in zip(checks.items(), states):
            if on is True or (on is None and self.resume_without_status):
                groups.setdefault((name, base), []).append(did)
                if isinstance(snap, dict):
                    self.snapshots[did] = snap
            else:
                log.info("effect %s not resumed on %s (reported %s)", name, did, on)
        for (name, base), ids in groups.items():
            self.start(ids, name, base)
        self._save()   # what was not resumed drops out

    # ------------------------------------------------------------ helpers, shutdown, status

    def _spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    async def close(self):
        """Shutdown: realtime off everywhere, captured state back (best effort, bounded). The state file
        stays as it was so resume() continues the effects after the restart."""
        self._closing = True
        for t in list(self.tasks):
            t.cancel()
        if self.poller:
            self.poller.cancel()
        jobs = []
        for did in list(self.bases):
            snap = self.snapshots.get(did)
            base = self.stop(did)
            jobs.append(self._restore(did, snap, base))
        await self.rt.close()
        if jobs:
            try:
                await asyncio.wait_for(asyncio.gather(*jobs), RESTORE_TIMEOUT)
            except (asyncio.TimeoutError, Exception) as e:  # noqa: BLE001
                log.warning("shutdown: restore incomplete: %s", e)

    def status(self) -> dict:
        now = time.monotonic()
        out = {}
        for did, spec in self.devices.items():
            h = self.health.get(did)
            out[did] = {"name": spec.name, "effect": self.running(did), "base": self.bases.get(did),
                        "state": "preparing" if did in self.pending else
                                 "streaming" if self.rt.owner(did) else "idle",
                        "tone": self.effective(did), "placement": {k: spec.placement.get(k)
                                                                    for k in ("side", "reverse", "gain")},
                        "health": h.dict() if h else None,
                        "last_seen_s": round(now - self.seen[did], 1) if did in self.seen else None,
                        "missed_polls": self.missed.get(did, 0),
                        "snapshot": self.snapshots.get(did),
                        **spec.driver.info()}
        return out

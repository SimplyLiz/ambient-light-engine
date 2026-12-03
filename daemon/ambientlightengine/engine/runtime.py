"""Runtime: the one clock for all light effects, asyncio-friendly (docs/spec/engine.md "Timing").

- play(name, effect, {key: Device}) binds lamps to an effect. A lamp (key) always belongs to exactly
  one effect: whoever binds it anew takes it over (adopt, without restarting the lamp).
- release(key) frees it and stops the driver's stream (restore=False: the caller takes the lamp
  over itself, e.g. with a direct command).
- tick(dt) is one frame, synchronous and deterministic (simulation time only, no clock).
- The loop runs only while something is bound. Missed ticks are dropped, not caught up: after a
  stall comes ONE frame with a larger time step, never a burst.
- Errors stay local: a broken effect loses its lamps, a broken driver its lamp; the rest keeps
  running. Every release (stop, error, cancel, shutdown) stops the stream.

Counters: frames = computed frames, sent = frames actually handed to drivers, dropped = dropped
ticks. What the lamp really shows only an optical measurement knows (displayed=None).
"""
import asyncio
import logging
from typing import Callable

from .field import Effect
from .mapper import Device

log = logging.getLogger("ambientlightengine.runtime")

KEEPALIVE = 1.0   # s; repeat an unchanged frame only this often (Govee drops realtime after ~60 s without frames)
MAX_STEP = 0.25   # s; largest simulation step after a stall


class Binding:
    def __init__(self, name: str, effect: Effect, guard, on_release):
        self.name = name
        self.effect = effect
        self.devices: dict[str, Device] = {}
        self.guard: Callable[[str], bool] | None = guard
        self.on_release: Callable[[str, str], None] | None = on_release


class Runtime:
    def __init__(self, fps: float = 20):
        self.fps = fps
        self.bindings: list[Binding] = []
        self.owners: dict[str, Binding] = {}
        self.t = 0.0                       # simulation time
        self.ticking = 0.0                 # s simulation time with the loop running (fps denominator)
        self.wall = 0.0                    # s wall clock with the loop running (only _run)
        self.frames = self.dropped = self.sent = self.errors = 0
        self.task: asyncio.Task | None = None

    # ------------------------------------------------------------ ownership

    def owner(self, key: str) -> Binding | None:
        return self.owners.get(key)

    def play(self, name: str, effect: Effect, devices: dict[str, Device], *,
             guard: Callable[[str], bool] | None = None,
             on_release: Callable[[str, str], None] | None = None) -> Binding:
        """guard(key) -> False releases the lamp (e.g. switched off by its user).
        on_release(key, reason) reports every release except a takeover by play()."""
        b = Binding(name, effect, guard, on_release)
        for key, dev in devices.items():
            old = self.owners.get(key)
            if old:
                dev.adopt(old.devices.pop(key))
                if not old.devices:
                    self.bindings.remove(old)
            else:
                dev.backend.start()
                dev.ready_t = self.t + getattr(dev.backend, "warmup", 0.0)
            self.owners[key] = b
            b.devices[key] = dev
        if b.devices:
            self.bindings.append(b)
            self._ensure_task()
        return b

    def release(self, key: str, reason: str = "stop", restore: bool = True) -> Binding | None:
        b = self.owners.pop(key, None)
        if not b:
            return None
        dev = b.devices.pop(key)
        if not b.devices:
            self.bindings.remove(b)
        if restore:
            try:
                dev.backend.stop()
            except Exception:  # noqa: BLE001 - cleanup must not fail
                log.exception("light %s: stopping the stream failed", key)
        if b.on_release:
            try:
                b.on_release(key, reason)
            except Exception:  # noqa: BLE001
                log.exception("light %s: on_release", key)
        return b

    def release_all(self, reason: str):
        for key in list(self.owners):
            self.release(key, reason)

    # ------------------------------------------------------------ clock

    def tick(self, dt: float):
        self.t += dt
        self.ticking += dt
        for b in list(self.bindings):
            if b.guard:
                for key in list(b.devices):
                    try:
                        alive = b.guard(key)
                    except Exception:  # noqa: BLE001
                        log.exception("light %s: guard", key)
                        alive = False
                    if not alive:
                        self.release(key, "guard")
            if not b.devices:
                continue
            try:
                b.effect.advance(dt)
                frames = {k: d.map(b.effect.sample(d.points), dt)
                          for k, d in b.devices.items() if self.t >= d.ready_t - 1e-9}
            except Exception:  # noqa: BLE001 - broken effect: release its lamps, the rest keeps running
                log.exception("light: effect %s failed", b.name)
                for key in list(b.devices):
                    self.release(key, "error")
                continue
            for key, raw in frames.items():
                d = b.devices[key]
                d.rendered += 1
                d.active += dt
                if raw == d.last and self.t - d.sent_t < KEEPALIVE:
                    d.unchanged += 1
                    continue
                try:
                    ok = d.backend.show(raw)
                except Exception:  # noqa: BLE001 - broken driver: release only this lamp
                    log.exception("light %s: driver failed", key)
                    self.release(key, "error")
                    continue
                if ok is False:
                    d.errors += 1
                    self.errors += 1
                else:
                    d.sent += 1
                    self.sent += 1
                    d.last, d.sent_t = raw, self.t
        self.frames += 1

    def _ensure_task(self):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return                          # without a loop (tests): call tick() by hand
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._run())

    async def _run(self):
        loop = asyncio.get_running_loop()
        period = 1 / self.fps
        nxt, step = loop.time(), period
        last = loop.time()
        try:
            while self.bindings:
                now = loop.time()
                self.wall += now - last
                last = now
                self.tick(min(step, MAX_STEP))
                nxt += period
                late = loop.time() - nxt
                if late > 0:                # tick missed: drop, do not catch up
                    missed = int(late / period) + 1
                    self.dropped += missed
                    nxt += missed * period
                    step = period * (missed + 1)
                else:
                    step = period
                await asyncio.sleep(max(0.0, nxt - loop.time()))
        except asyncio.CancelledError:
            self.release_all("cancel")
            raise
        except Exception:  # noqa: BLE001
            log.exception("light: clock aborted")
            self.release_all("error")

    async def run_for(self, secs: float = 0):
        """For tools: runs secs long (0 = until no lamp is bound), then close()."""
        self._ensure_task()
        try:
            if secs:
                await asyncio.sleep(secs)
            elif self.task:
                await self.task
        finally:
            await self.close()

    async def close(self):
        """Shutdown: release everything (stop streams), end the clock."""
        self.release_all("shutdown")
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.task = None

    def stats(self) -> dict:
        """Rates always over their own measuring time: fps_computed = frames / ticking time, fps_sent per
        lamp = sent / active time (after warm-up, only while bound). The lamp reports nothing back:
        displayed stays None."""
        return {
            "fps": self.fps, "frames": self.frames, "dropped": self.dropped,
            "sent": self.sent, "errors": self.errors, "displayed": None,
            "ticking_s": round(self.ticking, 2), "wall_s": round(self.wall, 2),
            "fps_computed": _rate(self.frames, self.ticking),
            "devices": {k: {"effect": b.name, "rendered": d.rendered, "sent": d.sent,
                            "unchanged": d.unchanged, "errors": d.errors, "displayed": None,
                            "curve": d.curve,
                            "floor": d.floor,
                            "tau": d.tau,
                            "active_s": round(d.active, 2), "fps_sent": _rate(d.sent, d.active),
                            **({"analysis": b.effect.stats()} if hasattr(b.effect, "stats") else {})}
                        for k, b in self.owners.items() for d in [b.devices[k]]},
        }


def _rate(n: int, secs: float) -> float | None:
    return round(n / secs, 2) if secs > 0 else None

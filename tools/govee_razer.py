#!/usr/bin/env python3
"""Govee LAN realtime ("razer") tester for single lamps.

Before running, set the lamp to an RGB colour with its usual controller (app, home automation): in white
temperature mode the H6076 ignores razer frames. Needs a host on the same subnet as the lamp (UDP 4003).

    govee_razer.py [--model H6076] probe HOST VARIANT N [SECONDS]   standing rainbow, N colours, 40 % bright
    govee_razer.py [--model H6076] wave  HOST FPS [SECONDS] [N]     travelling rainbow at FPS frames/s
    govee_razer.py [--model H6076] flag  HOST [HOST ...]            pride flag until Ctrl-C / SIGTERM
    govee_razer.py [--model H6076] fire  HOST [HOST ...] [fps=20 n=SEGMENTS bright=0.5 secs=0 sync=0]
                                                                    fireplace (embers, flames, wind), one fire per lamp
    govee_razer.py off   HOST [HOST ...]                            realtime off (lamp returns to its own colour)

VARIANT (header before the colours):
    stretch  BB 00 20 B0 01 N   stretched - shows real stripes on the H6076 (default of the engine)
    seg      BB 00 FA B0 00 N   segment mode as LedFx - H6076: only the first colour
    dynseg   BB LL LL B0 00 N   segment mode with the real length 2+3N
    dyngrad  BB LL LL B0 01 N   stretched with the real length

No strobing: patterns stand still or travel slowly (one round in 8 s). Large jumps at most 3 per second.
HOST is a lamp address; N defaults to the segment count of --model.
"""
import argparse
import asyncio
import colorsys
import signal
import socket
import sys
import time
from pathlib import Path

try:
    import ambientlightengine  # noqa: F401
except ImportError:     # run from a checkout without installing the package
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "daemon"))
from ambientlightengine.drivers.govee import PORT, PROFILES, GoveeLan, packet  # noqa: E402
from ambientlightengine.effects.fire import Fire  # noqa: E402
from ambientlightengine.engine import Device, Runtime, column  # noqa: E402
from ambientlightengine.effects.stripes import PRIDE  # noqa: E402

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def send(hosts, raw: list[int]):
    msg = packet(raw)
    for h in hosts:
        sock.sendto(msg, (h, PORT))


def header(variant: str, n: int) -> list[int]:
    ln = 2 + 3 * n
    return {"stretch": [0xBB, 0, 0x20, 0xB0, 1, n],
            "seg": [0xBB, 0, 0xFA, 0xB0, 0, n],
            "dynseg": [0xBB, ln >> 8, ln & 255, 0xB0, 0, n],
            "dyngrad": [0xBB, ln >> 8, ln & 255, 0xB0, 1, n]}[variant]


def rainbow(n: int, shift: float = 0.0, span: float = 0.8, val: float = 0.4) -> list[int]:
    out = []
    for i in range(n):
        r, g, b = colorsys.hsv_to_rgb((i / n * span + shift) % 1, 1, val)
        out += [round(r * 255), round(g * 255), round(b * 255)]
    return out


def on(hosts):
    send(hosts, [0xBB, 0, 1, 0xB1, 1])
    time.sleep(1.0)            # the lamp needs a moment before it accepts frames


def off(hosts, *_):
    send(hosts, [0xBB, 0, 1, 0xB1, 0])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="H6076", choices=sorted(PROFILES), help="lamp model (segment count)")
    ap.add_argument("cmd", choices=["probe", "wave", "flag", "fire", "off"])
    ap.add_argument("args", nargs="*")
    a = ap.parse_args(argv)
    cmd, args, segs = a.cmd, a.args, PROFILES[a.model].segments
    if not args:
        ap.error(f"{cmd}: HOST missing")
    if cmd == "off":
        off(args)
    elif cmd == "probe":
        if len(args) < 3:
            ap.error("probe: HOST VARIANT N [SECONDS]")
        host, variant, n = args[0], args[1], int(args[2])
        secs = float(args[3]) if len(args) > 3 else 8
        on([host])
        t0 = time.time()
        while time.time() - t0 < secs:
            send([host], header(variant, n) + rainbow(n))
            time.sleep(0.5)
        off([host])
        print(f"probe {variant} N={n} done")
    elif cmd == "wave":
        if len(args) < 2:
            ap.error("wave: HOST FPS [SECONDS] [N]")
        host, fps = args[0], float(args[1])
        secs = float(args[2]) if len(args) > 2 else 10
        n = int(args[3]) if len(args) > 3 else 6
        on([host])
        t0, k = time.time(), 0
        while (t := time.time() - t0) < secs:
            send([host], header("stretch", n) + rainbow(n, shift=t / 8, span=1.0))
            k += 1
            time.sleep(max(0, t0 + k / fps - time.time()))
        off([host])
        print(f"wave {fps} fps, {k} frames, N={n}")
    elif cmd == "flag":
        hosts = args
        signal.signal(signal.SIGTERM, lambda *_: (off(hosts), sys.exit(0)))
        on(hosts)
        try:
            while True:    # repeating the same frame keeps the mode (it ends after ~60 s otherwise)
                send(hosts, header("stretch", len(PRIDE)) + [c for col in PRIDE for c in col])
                time.sleep(0.5)
        except KeyboardInterrupt:
            off(hosts)
    elif cmd == "fire":
        opt = dict(x.split("=", 1) for x in args if "=" in x)
        hosts = [x for x in args if "=" not in x]
        n, bright = int(opt.get("n", segs)), float(opt.get("bright", 0.5))
        devs = {h: Device(GoveeLan(h, PROFILES[a.model]), column(n, x=i), brightness=bright)
                for i, h in enumerate(hosts)}
        rt = Runtime(fps=float(opt.get("fps", 20)))
        if opt.get("sync") == "1":
            rt.play("fire", Fire(), devs)                  # one fire over all lamps
        else:
            for h, d in devs.items():
                rt.play("fire", Fire(), {h: d})            # one fire per lamp
        signal.signal(signal.SIGTERM, lambda *_: (rt.release_all("shutdown"), sys.exit(0)))
        try:
            asyncio.run(rt.run_for(float(opt.get("secs", 0))))
        except KeyboardInterrupt:
            rt.release_all("shutdown")


if __name__ == "__main__":
    main()

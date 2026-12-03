#!/usr/bin/env python3
"""Reproducible ambient-light test sequence (~75 s): colour plates, gradients, dark scenes, noise,
letterbox and pillarbox, soft scene changes. No fast flashes: the largest change is a single hard cut
between two scenes of similar brightness.

    alp_sequence.py measure [--profile baseline cinema ...] [--set linear=1 ...]
        offline through Ambient + Device mapper (20 fps), figures per scene - A/B without hardware
    alp_sequence.py send HOST [--port 8131] [--src test.sequence] [--loop]
        as an ALP sender (10 Hz); the receiver must allow the sender address (daemon config: alp senders)
    alp_sequence.py video OUT.mp4
        as a video (ffmpeg) for a TV - the only way to test the sender's letterbox detection

Every scene is a function (t, side, y) -> sRGB 0..255; y 0 = bottom ... 1 = top, side "l"/"r".
Noise is deterministic (seeded per frame): the same sequence gives the same numbers.
"""
import argparse
import colorsys
import json
import math
import random
import socket
import subprocess
import sys
import time
import zlib
from pathlib import Path

try:
    import ambientlightengine  # noqa: F401
except ImportError:     # run from a checkout without installing the package
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "daemon"))

FIELDS = 7
HZ = 10
SETTLE = 2.0   # s; jitter is only counted after this (settled, without the scene entry)


def _mix(a, b, f):
    return tuple(x + (y - x) * f for x, y in zip(a, b))


def plate(c):
    return lambda t, side, y: c


def fade(a, b, dur):
    """Soft cross-fade between two scene functions (sRGB, like a video dissolve)."""
    return lambda t, side, y: _mix(a(t, side, y), b(t, side, y), min(1.0, t / dur))


def gradient(t, side, y):
    h = (0.6 if side == "l" else 0.05) + 0.03 * t
    lo = colorsys.hsv_to_rgb(h % 1, 0.9, 0.8)
    hi = colorsys.hsv_to_rgb((h + 0.15) % 1, 0.7, 1.0)
    return tuple(255 * v for v in _mix(lo, hi, y))


def dark(t, side, y):
    if t < 4:
        return (8, 6, 10)
    if t < 7:   # moonlight, top left
        return (20, 26, 48) if side == "l" and y > 0.5 else (9, 8, 12)
    k = 1 + 0.15 * math.sin(2 * math.pi * 0.5 * t)    # candle, bottom right, slow
    return (44 * k, 21 * k, 5 * k) if side == "r" and y < 0.5 else (8, 6, 8)


def day(t, side, y):
    return _mix((70, 120, 40), (150, 190, 235), y)


def night(t, side, y):
    return _mix((10, 12, 18), (25, 35, 70), y)


def interior(t, side, y):
    return (150, 95, 50) if side == "l" else (120, 80, 60)


def letterbox(t, side, y):
    return (200, 130, 60) if side == "l" else (40, 140, 150)


def _plates():
    cols = [(220, 30, 30), (30, 200, 60), (30, 60, 220), (255, 200, 150), (30, 200, 200), (200, 40, 180)]
    out = []
    for i, c in enumerate(cols):
        if i:
            out.append(("fade", 2.0, fade(plate(cols[i - 1]), plate(c), 2.0), {}))
        out.append(("plate", 3.0, plate(c), {}))
    return out


SCENES = [
    *_plates(),
    ("gradient", 8.0, gradient, {}),
    ("dark", 10.0, dark, {}),
    ("grey+noise", 6.0, plate((128, 128, 128)), {"noise": 6}),
    ("letterbox", 6.0, letterbox, {"bars": 2.39}),
    ("pillarbox", 6.0, letterbox, {"pillar": 4 / 3}),
    ("day", 4.0, day, {"noise": 3}),
    ("day->night", 3.0, fade(day, night, 3.0), {}),
    ("night", 4.0, night, {"noise": 3}),
    ("cut->interior", 4.0, interior, {}),
]


def timeline():
    t0 = 0.0
    for name, dur, fn, opt in SCENES:
        yield t0, name, dur, fn, opt
        t0 += dur


DURATION = sum(s[1] for s in SCENES)


def scene_at(t):
    for t0, name, dur, fn, opt in timeline():
        if t < t0 + dur:
            return name, t - t0, fn, opt
    return None


def color(t, side, y, frame):
    s = scene_at(t)
    if not s:
        return (0, 0, 0)
    _, tl, fn, opt = s
    c = fn(tl, side, y)
    n = opt.get("noise", 0)
    if n:
        r = random.Random(zlib.crc32(f"{frame}/{side}/{round(y, 3)}".encode()))   # not hash(): str hashes vary per process
        c = tuple(v + r.uniform(-n, n) for v in c)
    return tuple(max(0, min(255, round(v))) for v in c)


def frames(hz=HZ):
    """ALP edges as a sender delivers them: FIELDS fields per side, field centres."""
    for i in range(int(DURATION * hz)):
        t = i / hz
        yield t, scene_at(t)[0], {s: [list(color(t, s, (k + 0.5) / FIELDS, i)) for k in range(FIELDS)]
                                  for s in ("l", "r")}


# ------------------------------------------------------------ measure

class _Null:
    warmup = 0.0

    def start(self):
        pass

    def stop(self):
        pass

    def show(self, raw):
        return True


def measure(profile: str, over: dict, fps=20) -> dict:
    from ambientlightengine.effects.ambient import Ambient, Tuning, luma, to_lin
    from ambientlightengine.engine import Device, Runtime, column
    from ambientlightengine.sources.alp import Receiver

    now = [0.0]
    rx = Receiver(clock=lambda: now[0])
    rt = Runtime(fps)
    tu = Tuning().set(profile, **over)
    devs = {s: Device(_Null(), column(FIELDS, -1.0 if s == "l" else 1.0)) for s in ("l", "r")}
    rt.play("Ambilight", Ambient(rx, tu), devs)
    src = list(frames())
    per: dict[str, dict] = {}
    prev = None
    j, dt, seq = 0, 1 / fps, 0
    for i in range(int(DURATION * fps)):
        now[0] = i * dt
        while j < len(src) and src[j][0] <= now[0] + 1e-9:
            seq += 1
            rx.feed(json.dumps({"alp": 1, "src": "seq", "seq": seq, "hz": HZ, "edges": src[j][2]}).encode(),
                    now=now[0])
            j += 1
        rt.tick(dt)
        out = [d.last for d in devs.values()]
        name, tl, _, _ = scene_at(now[0])
        m = per.setdefault(name, {"n": 0, "lum": 0.0, "sat": 0.0, "rate": 0.0, "jit": 0.0, "nj": 0})
        segs = [o[k:k + 3] for o in out for k in range(0, len(o), 3)]
        lin = [[to_lin(v / 255) for v in c] for c in segs]
        m["n"] += 1
        m["lum"] += sum(luma(c) for c in lin) / len(lin)
        m["sat"] += sum((max(c) - min(c)) / max(c) if max(c) > 0 else 0 for c in segs) / len(segs)
        if prev:
            d = max(abs(a - b) for o, p in zip(out, prev) for a, b in zip(o, p)) / 255
            m["rate"] = max(m["rate"], d / dt)
            if tl >= SETTLE:
                m["nj"] += 1
                m["jit"] += sum(abs(a - b) for o, p in zip(out, prev) for a, b in zip(o, p)) / (255 * len(segs) * 3)
        prev = out
    res = {}
    for name, m in per.items():
        n = m["n"]
        res[name] = {"lum": m["lum"] / n, "sat": m["sat"] / n, "max_hub_s": m["rate"],
                     "jitter": m["jit"] / m["nj"] if m["nj"] else 0.0}
    return res


def _over(pairs):
    out = {}
    for p in pairs or []:
        k, v = p.split("=", 1)
        out[k] = v.lower() in ("1", "true", "yes") if v.lower() in ("0", "1", "true", "false", "yes", "no") else float(v)
    return out


def cmd_measure(a):
    over = _over(a.set)
    runs = {p + ("*" if over else ""): measure(p, over) for p in a.profile}
    names = list(next(iter(runs.values())))
    for k in ("lum", "sat", "max_hub_s", "jitter"):
        print(f"\n{k}".ljust(17) + "".join(f"{p[:11]:>12}" for p in runs))
        for n in names:
            print(n[:15].ljust(16) + "".join(f"{r[n][k]:12.4f}" for r in runs.values()))
    print("\nlum = mean linear luminance of the lamps, sat = mean saturation, max_hub_s = largest "
          "change per second (share of full swing, engine limit ~2), jitter = mean change per frame from 2 s after scene start.")


# ------------------------------------------------------------ send

def cmd_send(a):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    seq = 0
    try:
        while True:
            start = time.monotonic()
            last = None
            for t, name, edges in frames():
                if name != last:
                    print(f"{t:5.1f} s  {name}", flush=True)
                    last = name
                seq += 1
                msg = {"alp": 1, "src": a.src, "seq": seq, "t": int(t * 1000), "hz": HZ,
                       "pos": int(t * 1000), "edges": edges}
                sock.sendto(json.dumps(msg).encode(), (a.host, a.port))
                time.sleep(max(0.0, start + t + 1 / HZ - time.monotonic()))
            if not a.loop:
                break
    finally:
        seq += 1
        sock.sendto(json.dumps({"alp": 1, "src": a.src, "seq": seq, "t": 0, "stop": True}).encode(),
                    (a.host, a.port))


# ------------------------------------------------------------ video

def cmd_video(a, w=640, h=360, fps=25):
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264",
                             "-pix_fmt", "yuv420p", "-crf", "16", a.out], stdin=subprocess.PIPE)
    for i in range(int(DURATION * fps)):
        t = i / fps
        _, _, _, opt = scene_at(t)
        bar = round((h - w / opt["bars"]) / 2) if opt.get("bars") else 0
        side = round((w - h * opt["pillar"]) / 2) if opt.get("pillar") else 0
        inner = w - 2 * side
        rows = []
        for r in range(h):
            if r < bar or r >= h - bar:
                rows.append(bytes(3 * w))
                continue
            y = 1 - (r - bar + 0.5) / (h - 2 * bar)
            rows.append(bytes(3 * side) + bytes(color(t, "l", y, i)) * (inner // 2)
                        + bytes(color(t, "r", y, i)) * (inner - inner // 2) + bytes(3 * side))
        proc.stdin.write(b"".join(rows))
    proc.stdin.close()
    proc.wait()
    print(f"{a.out}: {DURATION:.0f} s, {w}x{h}, {fps} fps")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure")
    m.add_argument("--profile", nargs="+", default=["baseline"])
    m.add_argument("--set", nargs="*", help="single stages, e.g. linear=1 accent=0.2")
    s = sub.add_parser("send")
    s.add_argument("host")
    s.add_argument("--port", type=int, default=8131)
    s.add_argument("--src", default="test.sequence")
    s.add_argument("--loop", action="store_true")
    v = sub.add_parser("video")
    v.add_argument("out")
    a = ap.parse_args()
    {"measure": cmd_measure, "send": cmd_send, "video": cmd_video}[a.cmd](a)


if __name__ == "__main__":
    main()

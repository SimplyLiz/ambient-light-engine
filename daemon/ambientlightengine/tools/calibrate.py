"""Govee calibration plan: slow, static colours for measuring a lamp (blocks A-G).

DESIGN ONLY, never executed against a lamp so far. A hardware run needs the explicit approval of
the person responsible for the installation for that run.

    python -m ambientlightengine.tools.calibrate plan [BLOCKS]          print steps and total time, sends nothing
    python -m ambientlightengine.tools.calibrate run HOST --approved [BLOCKS] [--end R,G,B] [--log FILE]

BLOCKS: letters A-G (default: all). Without --approved, `run` refuses and exits 2.

Slow light only: every step holds >= MIN_HOLD s, every transition is a linear ramp in sent values of
>= MIN_RAMP s and <= MAX_RATE codes/s per channel (a full swing takes >= 4 s). Uses the engine's own
razer driver (drivers.govee), stretched mode, 7 segments. Blocks E and F ask the operator to change
brightness / white temperature with the lamp's usual controller (app, home automation) in between.
"""
import argparse
import json
import sys
import threading
import time
from dataclasses import dataclass

from ..drivers.govee import DEFAULT, FALLBACK
from ..drivers.govee import GoveeLan as GoveeRazer

N = DEFAULT.segments    # 7 on the H6076
MIN_HOLD = 10.0         # s per step
MIN_RAMP = 3.0          # s per transition
MAX_RATE = 64.0         # codes per second per channel
FPS = 10                # frames per second during ramps
KEEPALIVE = 1.0         # s; resend during holds (lamp drops razer after ~60 s without frames)
REST = (16, 16, 16)     # dark grey between blocks
END = FALLBACK          # default end colour = the session's fallback RGB

RGB = tuple[int, int, int]


@dataclass
class Step:
    id: str
    colors: list[RGB]           # N colours, bottom -> top
    hold: float = MIN_HOLD
    manual: str | None = None   # operator instruction; hold until Enter
    ask: bool = False           # after the step: "razer still visible?"


def uni(c: RGB) -> list[RGB]:
    return [tuple(c)] * N


def scale(c: RGB, k: float) -> RGB:
    return tuple(round(v * k) for v in c)   # like Device.map: multiply, then round


def block_a():
    cols = {"R": (255, 0, 0), "G": (0, 255, 0), "B": (0, 0, 255), "C": (0, 255, 255),
            "M": (255, 0, 255), "Y": (255, 255, 0), "W": (255, 255, 255)}
    yield Step("A-dark", uni((0, 0, 0)))
    for level in (128, 255):
        for name, c in cols.items():
            yield Step(f"A-{name}{level}", uni(scale(c, level / 255)))


def block_b():
    yield Step("B-dark", uni((0, 0, 0)))
    for v in (2, 4, 8, 16, 32, 64, 128, 192, 255):
        yield Step(f"B-grey{v}", uni((v, v, v)))
    for name, c in (("forest-dark", (41, 50, 42)), ("forest", (98, 120, 85)),
                    ("lavender", (115, 128, 139)), ("warm", (128, 120, 110)), ("cool", (110, 120, 128))):
        yield Step(f"B-{name}", uni(c))


def block_c():
    for ch, name in enumerate("RGB"):
        yield Step(f"C-{name}-dark", uni((0, 0, 0)))
        for v in (1, 2, 4, 8, 16, 32, 64, 96, 128, 192, 255):
            c = [0, 0, 0]
            c[ch] = v
            yield Step(f"C-{name}{v}", uni(tuple(c)))


def block_d():
    yield Step("D-dark", uni((0, 0, 0)))
    for name, c in (("orange", (255, 128, 0)), ("teal", (0, 128, 128)), ("forest", (98, 120, 85)),
                    ("grey", (128, 128, 128))):
        for k in (1 / 16, 1 / 8, 1 / 4, 1 / 2, 1):   # dark -> bright
            yield Step(f"D-{name}x{k:g}", uni(scale(c, k)))


def block_e():
    for name, c in (("grey", (128, 128, 128)), ("teal", (0, 128, 128))):
        yield Step(f"E-{name}-ha100", uni(c), manual="lamp brightness 100 % (start)", ask=True)
        for pct in (80, 60, 40, 20, 100):
            yield Step(f"E-{name}-ha{pct}", uni(c), manual=f"set lamp brightness to {pct} %", ask=True)


def block_f():
    w = (255, 255, 255)
    yield Step("F-dark", uni((0, 0, 0)))
    for name, c in (("R", (255, 0, 0)), ("G", (0, 255, 0)), ("B", (0, 0, 255)), ("W", w)):
        yield Step(f"F-closeup-{name}", uni(c), manual="close-up of the diffuser")
    yield Step("F-ha6500", uni(w), manual="white 6500 K via the lamp controller, photo, then back to RGB mode", ask=True)
    yield Step("F-ha2700", uni(w), manual="white 2700 K via the lamp controller, photo, then back to RGB mode", ask=True)


def block_g():
    black, w = (0, 0, 0), (128, 128, 128)
    yield Step("G-dark", uni(black))
    for i in range(N):
        yield Step(f"G-seg{i}", [w if j == i else black for j in range(N)])
    half = N // 2
    for name, lo, hi in (("red-blue", (255, 0, 0), (0, 0, 255)), ("red-green", (255, 0, 0), (0, 255, 0))):
        yield Step(f"G-{name}", [lo] * half + [black] * (N - 2 * half) + [hi] * half)


BLOCKS = {"A": block_a, "B": block_b, "C": block_c, "D": block_d, "E": block_e, "F": block_f, "G": block_g}


def plan(blocks: str = "ABCDEFG") -> list[Step]:
    steps: list[Step] = []
    for b in blocks.upper():
        steps.append(Step(f"{b}-rest", uni(REST)))
        steps.extend(BLOCKS[b]())
    steps.append(Step("rest", uni(REST)))
    return steps


def ramp_time(a: list[RGB], b: list[RGB]) -> float:
    delta = max(abs(x - y) for ca, cb in zip(a, b) for x, y in zip(ca, cb))
    return max(MIN_RAMP, delta / MAX_RATE)


def duration(steps: list[Step], start: list[RGB] | None = None) -> float:
    prev, t = start or uni((0, 0, 0)), 0.0
    for s in steps:
        t += ramp_time(prev, s.colors) + s.hold
        prev = s.colors
    return t


def frames(a: list[RGB], b: list[RGB]):
    """Linear ramp a -> b in sent values, FPS frames per second, ends exactly on b."""
    n = max(1, round(ramp_time(a, b) * FPS))
    for i in range(1, n + 1):
        f = i / n
        yield [tuple(round(x + (y - x) * f) for x, y in zip(ca, cb)) for ca, cb in zip(a, b)]


def flat(cols: list[RGB]) -> list[int]:
    return [v for c in cols for v in c]


# ------------------------------------------------------------ run (needs approval)

def run(host: str, steps: list[Step], end: RGB, log_path: str):
    lamp = GoveeRazer(host)
    log = open(log_path, "a")
    cur = uni((0, 0, 0))

    def note(step: str, **kw):
        log.write(json.dumps({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "step": step, **kw}) + "\n")
        log.flush()

    def go(target):
        nonlocal cur
        for fr in frames(cur, target):
            lamp.show(flat(fr))
            time.sleep(1 / FPS)
        cur = target

    def hold(secs):
        t_end = time.monotonic() + secs
        while time.monotonic() < t_end:
            lamp.show(flat(cur))
            time.sleep(min(KEEPALIVE, max(0.0, t_end - time.monotonic())))

    lamp.start()
    time.sleep(lamp.warmup)
    lamp.show(flat(cur))
    try:
        for s in steps:
            go(s.colors)
            note(s.id, phase="hold", colors=s.colors)
            print(f"{s.id:22} {s.colors[0]} ...  {s.manual or ''}", flush=True)
            hold(s.hold)
            if s.manual:   # keep the frame alive while the operator works
                done = threading.Event()
                threading.Thread(target=lambda: (input("  Enter when done ... "), done.set()), daemon=True).start()
                while not done.is_set():
                    lamp.show(flat(cur))
                    done.wait(KEEPALIVE)
            if s.ask:
                seen = input("  razer still visible? y/n ").strip().lower().startswith("y")
                note(s.id, phase="ask", razer_visible=seen)
                if not seen:
                    lamp.start()
                    time.sleep(lamp.warmup)
                    lamp.show(flat(cur))
        go(uni(end))
        note("end", colors=uni(end))
    except KeyboardInterrupt:
        note("abort")
        for fr in frames(cur, uni((0, 0, 0))):
            lamp.show(flat(fr))
            time.sleep(1 / FPS)
    finally:
        lamp.stop()
        log.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("blocks", nargs="?", default="ABCDEFG")
    r = sub.add_parser("run")
    r.add_argument("host")
    r.add_argument("blocks", nargs="?", default="ABCDEFG")
    r.add_argument("--approved", action="store_true", help="the installation owner approved this hardware run")
    r.add_argument("--end", default=",".join(map(str, END)))
    r.add_argument("--log", default="govee_calibrate.jsonl")
    a = ap.parse_args(argv)
    if any(b not in BLOCKS for b in a.blocks.upper()):
        ap.error(f"blocks: {''.join(BLOCKS)}")
    steps = plan(a.blocks)
    if a.cmd == "plan":
        for s in steps:
            print(f"{s.id:22} hold {s.hold:4.0f} s  {s.colors}" + (f"  [{s.manual}]" if s.manual else ""))
        manual = sum(1 for s in steps if s.manual)
        print(f"{len(steps)} steps, {duration(steps) / 60:.1f} min without manual steps, {manual} manual steps")
        return 0
    if not a.approved:
        print("Refused: hardware run only with explicit approval (--approved). Nothing sent.", file=sys.stderr)
        return 2
    end = tuple(int(v) for v in a.end.split(","))
    run(a.host, steps, end, a.log)
    return 0


if __name__ == "__main__":
    sys.exit(main())

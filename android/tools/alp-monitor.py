#!/usr/bin/env python3
"""ALP monitor: listens for Ambient Light Protocol datagrams and draws each sender's edges as colour blocks.

Terminal with 24-bit colour. One line per sender: left (bottom→top) | top | bottom | right (bottom→top),
then rate, position and the age of the last datagram. Stdlib only. Ctrl-C ends it.
"""
import argparse
import json
import socket
import sys
import time

TIMEOUT = 1.0  # ALP: a sender silent this long counts as stopped


def blocks(fields):
    return "".join(f"\x1b[48;2;{r};{g};{b}m  " for r, g, b in fields) + "\x1b[0m"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8131)
    args = ap.parse_args()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", args.port))
    s.settimeout(0.1)
    senders = {}  # src -> state
    print(f"ALP monitor on UDP {args.port}", flush=True)
    while True:
        try:
            data, addr = s.recvfrom(65535)
            msg = json.loads(data.decode())
            if msg.get("alp") != 1:
                continue
            src = msg.get("src", "?")
            st = senders.setdefault(src, {"n": 0, "since": time.time(), "seq": -1})
            seq = msg.get("seq", 0)
            if st.get("state") == "live" and seq <= st["seq"]:
                st["stale"] = st.get("stale", 0) + 1
                continue
            st["seq"] = seq
            st["at"] = time.time()
            st["addr"] = addr[0]
            if msg.get("stop"):
                st["state"] = "stop"
            else:
                st["state"] = "live"
                st["n"] += 1
                st["msg"] = msg
        except socket.timeout:
            pass
        except (ValueError, UnicodeDecodeError):
            continue
        now = time.time()
        lines = []
        for src, st in senders.items():
            age = now - st.get("at", now)
            state = st.get("state")
            if state == "live" and age > TIMEOUT:
                state = "timeout"
            m = st.get("msg", {})
            e = m.get("edges", {})
            rate = st["n"] / max(1e-3, now - st["since"])
            pos = m.get("pos")
            bar = " | ".join(blocks(e[k]) for k in ("l", "t", "b", "r") if k in e) if state == "live" else ""
            lines.append(f"{src} ({st.get('addr')}) {state:7} seq {st['seq']:6} {rate:4.1f}/s pos {pos if pos is not None else '-':>8}  {bar}")
        sys.stdout.write("\x1b[H\x1b[J" + "\n".join(lines) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass

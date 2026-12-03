# Architecture

How the parts fit together, who is responsible for what, and how time flows through the chain. The normative
details are in [`spec/engine.md`](spec/engine.md) and [`spec/alp-v1.md`](spec/alp-v1.md); this page explains the
shape. Reasons for the choices are in [`design-decisions.md`](design-decisions.md).

## Layers

```
 video app (sender)                      light engine (receiver)                                  lamps
┌──────────────────────┐   ALP v1    ┌──────────────────────────────────────────────────────┐
│ PixelCopy of the     │  UDP 8131   │ Source ──Frame──▶ Effect ──sample(points)──▶ Device  │  Govee LAN razer
│ app's SurfaceView    │ ──────────▶ │ (ALP receiver,     (ambient, fire,           (EMA,    │ ─────────────────▶
│ → correction, HDR    │  edge       │  procedural)        stripes)                  curve,  │  WLED DDP / UDP
│ → edge fields (sRGB) │  colours    │                                               floor,  │  (Hue Entertainment
└──────────────────────┘  10 Hz      │        Runtime: one 20 Hz clock, one owner     gain)  │   planned, v0.2)
                                     │        per lamp ──RGB8──▶ Driver                      │
                                     │        Session: take, release, guard, resume          │
                                     └──────────────────────────▲───────────────────────────┘
                                                                │ HTTP control plane (on/off, effect,
                                                                │ strength, live tuning, status)
                                                       Home Assistant, scripts, UIs (clients)
```

| Layer | Code | Job |
|---|---|---|
| Sender | `android/ambientlight` | Copy the picture, fix what the copy gets wrong, decode HDR, find letterbox bars, reduce each edge strip to a few sRGB fields, send ALP. Knows no lamp. |
| Source | `ambientlightengine.sources` | Offer the current frame: ALP receiver (validation, allowlist, arbitration, timeout) or a procedural source set by code. |
| Effect | `ambientlightengine.effects` | Turn a frame (or nothing) into colours at points in room coordinates. Ambient owns the flash limit (slew). |
| Device | `ambientlightengine.engine.mapper` | Per lamp: temporal smoothing (EMA), transfer curve, floor, white balance, strength → RGB8. The only place that corrects the lamp. |
| Runtime | `ambientlightengine.engine.runtime` | One clock for all lamps, ownership, warm-up, dedupe and keepalive, release on errors. |
| Driver | `ambientlightengine.drivers` | Wire format per device family, plus session commands (take, restore, status). |
| Session | `ambientlightengine.session` | Take a lamp (snapshot, on, RGB mode), release and restore, guard (lamp switched off), persist and resume. |
| Control | `ambientlightengine.control` | HTTP/JSON for everything a user or automation wants to change. |

## The ALP boundary: who does what

The ALP datagram is the only contract between a video app and the engine. Everything that needs the picture
happens before it; everything that needs a lamp happens after it.

| Sender (before ALP) | Engine (after ALP) |
|---|---|
| Capture (PixelCopy) and its correction, e.g. YCbCr→RGB with the right matrix instead of always BT.601 | Receive, validate, sender allowlist, arbitration (first live sender keeps the light) |
| HDR (PQ, HLG) → sRGB, 203 nits as white | Spatial mapping: field → segment, side, `reverse`, interpolation between fields |
| Letterbox/pillarbox detection, strip depth | Temporal behaviour and flash limit (slew ≤ 2/s, EMA tau ≥ 0.1 s) |
| Pixel mixing per field (production: mean in linear light) | Physical lamp correction: linearity (`curve`), white balance (`gain`), `floor`; strength |
| Output: one 8-bit sRGB value per field | Driver, session, control plane |

Neither side boosts saturation. The engine never mixes pixels or corrects the capture; the sender never smooths,
limits or knows a lamp. What ALP carries is display-referred 8-bit sRGB (BT.709 primaries, sRGB transfer, full
range, D65); the engine never converts primaries.

## Data flow of one ambient frame

1. **Capture** (sender thread, 10 Hz by default): PixelCopy of the video `SurfaceView` into a 128×72 bitmap
   (`f16-ext` where the device allows it). On a device measured to decode YCbCr with BT.601 (so far only MediaTek
   MT5895) a fixed 3×3 matrix undoes that. PQ/HLG are decoded to light, 203 nits = 1.0, BT.2020 → BT.709, sRGB curve.
2. **Fields**: per side a strip of 15 % of the picture width (bars excluded), 7 fields bottom → top, each the mean in
   linear light, re-encoded to sRGB 0..255.
3. **ALP**: one JSON datagram, ≤ 1200 bytes, `l`/`r` edges, `seq`, `t`, `hz`, `pos`. Stop datagram on pause, seek,
   buffering, end, error.
4. **Receiver**: drops invalid and stale datagrams, applies the allowlist, picks the first live sender, forgets a
   sender after 1 s of silence.
5. **Ambient effect** (every tick): scene luminance, optional processing stages (all off in `baseline`), then per
   field and channel a step towards the target of at most `slew · dt` (slew ≤ 2.0 full scale/s) on sRGB codes. No
   sender: a slow fade (full swing ≥ 2.5 s) to a very dark violet idle colour; the lamps stay in realtime mode.
6. **Sample**: each lamp samples its points (`side` gives x = −1/0/+1, `reverse` flips y) by interpolating between
   fields.
7. **Device.map**: EMA with the lamp's `tau` on the codes, then `curve`, then `floor` (fill with white up to the
   floor), then `gain` and strength, then `round()` to RGB8.
8. **Runtime**: if the RGB8 frame equals the last one sent and less than 1 s has passed, skip it; else hand it to the
   driver (`show()` never blocks; a full send buffer drops the frame).
9. **Driver**: Govee: base64 razer frame to UDP 4003. WLED: DDP or DRGB/DNRGB.

## Timing

| Stage | Rate | Notes |
|---|---|---|
| Sender capture and ALP | 10 Hz default (`hz` 2..30) | One copy in flight; a still picture is still sent at `hz` (receiver timeout 1 s). |
| Engine clock | 20 Hz fixed (`dt` 50 ms) | Missed deadlines are counted and folded into one larger `dt` (≤ 0.25 s), never a burst. |
| Between two ALP frames | 2 ticks | Slew and EMA keep moving, so the engine interpolates; the sender does not. |
| Sent to a lamp | ≤ 20/s | Unchanged RGB8 frames are skipped; keepalive at least every 1 s. Measured on the reference installation: about 14 and 11.7 packets/s for two lamps while video played ([`measurements.md`](measurements.md)). |
| Govee warm-up | 1.0 s after realtime-on | Plus 1.0 s session warm-up after the take commands. |

Latency from a picture change to the lamp has these parts: capture phase (0–100 ms at 10 Hz), copy (measured
p50 4–43 ms, bimodal per run), network, tick phase (0–50 ms), slew and EMA (the step response: 90 % of a full swing after
about 580–780 ms depending on calibration, computed offline), and the lamp itself (unknown). End-to-end optical
latency has never been measured.

## Session around the stream

`idle → preparing → streaming → idle`. Taking a Govee lamp means: read its state (`devStatus`), switch it on, put it
into RGB mode (razer is ignored in white-temperature mode), brightness 100 %, wait, realtime on. Strength is applied
in the values, not with the lamp's brightness command. Releasing means realtime off and a best-effort restore of the
snapshot ([`limitations.md`](limitations.md): restore is unmeasured). A lamp that reports "off" in a status poll is
released without restore (its user switched it off). Running effects are persisted and resumed after a restart if
the lamp still reports "on".

## Server mode and direct mode

- **Server mode (v0.1):** the Python daemon in `daemon/` runs on a small always-on host in the same network as the
  lamps. Video apps only send ALP; Home Assistant and other systems use the HTTP control plane. This is what the
  reference installation runs (with its own, older host).
- **Direct mode (later):** the engine runs inside the Android app, which then talks to the lamps itself. No extra
  host, but: lamps must be listed statically (Govee discovery is multicast and does not cross subnets), Hue pairing
  secrets would live on the TV, and a daemon and a TV must never drive the same lamp at once (arbitration is an open
  design question). See [`hardware.md`](hardware.md#network).

## What `conformance/` is for

The engine is defined twice: as text ([`spec/engine.md`](spec/engine.md)) and as golden vectors produced by the
reference implementation ([`conformance/`](../conformance/README.md)). Mapping, calibration steady state, the
ambient effect over a scripted scenario, the full step response and clock/arbitration timing are pinned byte for
byte. The daemon checks itself against them; a second implementation (e.g. Kotlin for direct mode) is done when it
reproduces them. This makes porting a conformance task instead of re-inventing behaviour, and it keeps measured
numbers (step response, packet rate) valid across implementations. Not covered: the fire effect (seeded RNG),
session commands, driver wire formats.

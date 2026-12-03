# Measurements

Every result the engine and the sender library rest on, with the method and what it implies. "Measured on the
reference installation" means the private installation this repository was extracted from: an Android TV (Sony
Bravia, MediaTek MT5895, Android TV 12) as sender, two Govee H6076 floor lamps standing indirectly beside the TV, the
reference engine (same numerics as `daemon/`, pinned by `conformance/`). **None of these were taken with this
repository's daemon on real hardware** ([`limitations.md`](limitations.md)).

Markers: **measured**, **measured offline** (real code, fake clock and fake lamp, no network), **observed** (by eye,
no instrument), **upstream**, **assumption**, **unknown**, **open**. How to repeat them: [`measuring.md`](measuring.md).

## Sender: capture

### Capture cost and dropped frames — measured

Method: PixelCopy of the player's `SurfaceView` on its own thread, one copy in flight, two to six 10-s windows per
setting; "dropped" = the decoder's `droppedBufferCount`; copy time = request to callback; evaluation = reading
pixels + matrix + transfer + edge fields.

| Material | Dropped without / with capture | Copy p50 / p95 / p99 (ms) |
|---|---|---|
| 1080p60 HEVC SDR | 0 / 0 | 18 / 21 / 24 |
| 1080p50 AVC broadcast (live) | 0 / 0 | 18 / 22 / 23 |
| 4K60 HEVC SDR 40 Mbit/s | 0 / 0 | 37 / 41 / 47 |
| 4K60 HEVC HDR10 40 Mbit/s | 0 / 0 | 38 / 43 / 49 |

(64×36, ARGB_8888, 10 Hz.) Later runs over 26 combinations (64×36, 128×72, 256×144; `argb8888` / `f16-ext`; matrix
correction on/off; 1080p SDR and 4K HDR10): **0 dropped frames in every window, start included.**

- Copy latency is **bimodal per run**: either 4–13 ms or 19–43 ms p50, independent of bitmap, size and correction, and
  it changes between runs of the same setting. Probably the phase to the frame sequence at start (assumption). An
  earlier "128×72 costs 19 ms" was this effect, not the size.
- The copy time is waiting on the capture thread, not work on the UI or render thread.
- Evaluation p95: 128×72 `f16-ext` with correction 6–12 ms; 256×144 PQ about 35 ms (a third of a core at 10 Hz;
  the PQ curve per pixel dominates, not the matrix). 64×36 8-bit: 0.1–0.5 ms.
- First window after start: outliers up to 130 ms and some `ERROR_SOURCE_NO_DATA` until the first frame exists.
- Also without drops at 4K: 32×18, 128×72; 1, 5, 10 and 20 Hz.

Implies: capture at 128×72 / 10 Hz is free in terms of playback on this SoC. Tunnelled playback was not used and not
examined.

### Capture correctness — measured

- The copy is the video picture: pulled as PNG it shows the test pattern, not black and not UI. Subtitles and
  overlays live in other windows and are not in the copy.
- It is current: at 1080p every copy differs from the previous one (100 of 100).
- 4K stays 4K (surface buffer 3840×2160), HDR stays HDR (layer remains `BT2020_ITU_PQ`) with and without capture.
- Orientation: a clip with red left, blue right, yellow top, white bottom arrived as `l` red, `r` blue, `l[0]` white,
  `r[6]` yellow.
- Letterbox: 2.39:1 inside a 16:9 clip was detected after 2 s as 5 of 36 rows top and bottom.
- Seek: no colours go out until the player reports the first frame at the new position; after a jump back from 18 s
  to 7.4 s the first packet already carried the colours of 7.4 s.
- Receiver gone (port closed): 0 dropped frames; playback does not notice.
- The earlier Media3 `GlEffect` path: 1080p with 8–43 dropped frames at start; 4K fell to 12–16 fps even without
  readback; only 1080p reached the panel; HDR converted to SDR.

Not examined: MediaProjection (black on the hardware overlay is upstream, from Universal Ambient Light), real DRM
sources, Dolby Vision, HLG on the device.

### PixelCopy decodes YCbCr with BT.601 — measured

Method: test-pattern clips with known patch values, `f16-ext` copies (keep negative and > 1 values), a fit of the
3×3 matrix that explains the error.

| Clip | Video matrix | Explained by decoding with | Largest residual |
|---|---|---|---|
| 4K SDR | BT.709 | BT.601 | 0.005 |
| 4K PQ | BT.2020 | BT.601 | 0.010 |
| 4K HLG | BT.2020 | BT.601 | 0.008 |

Every other pairing leaves 0.10–0.18. Grey patches arrive exactly (±1 step); coloured patches were off by up to
26 steps (green high, red and blue low, cross-talk). PQ decoding in the library matches from 1 to 4000 nits within
about 3 %. Range: limited-range video is expanded correctly by the copy (10-bit 64 → 0, 940 → 1.0); full range is
unmeasured.

Correction `decode(video matrix) · encode(BT.601)` on the code values, before any curve (held-out validation patches,
error in 1/255 steps, worst patch):

| Clip | Copy | Code error without → with |
|---|---|---|
| 1080p SDR BT.601 | f16-ext | 1.0 → 1.0 (nothing to correct) |
| 1080p SDR BT.709 | f16-ext | 23.7 → 1.0 |
| 1080p SDR BT.709 | argb8888 | 24.0 → 6.6 |
| 4K PQ BT.2020 | f16-ext | 6.1 → 2.3 |
| 4K HLG BT.2020 | f16-ext | 9.9 → 2.3 |

With an 8-bit copy the values the wrong matrix pushed outside 0..1 are already clipped: everyday colours improve, but
fully saturated BT.709 colours get **worse** (pure green: copy 1.17 → clipped 1.0 → corrected 0.85; worst patch 22 → 37
sRGB steps). Hence the correction runs only with `f16-ext` and only on hardware measured to need it (`mt5895`).
128×72 gives the same values as 64×36.

Implies: on this SoC every SDR BT.709 video reached the lamps with a visible colour error before the correction. The
panel shows video through another path (HWC); whether the panel has the error is not established.

### HDR decode — measured

A test-pattern patch: HDR copy 118,100,143 (raw PQ codes read as sRGB), same scene in SDR 160,106,248, after the
library's decode 165,97,244. `f16-linear` linearises with the sRGB curve (wrong for PQ); BT.2020 bitmaps re-convert the
supposed sRGB values (unusable). No bitmap format delivers tone-mapped HDR.

### Field reducers — measured offline on device dumps

Six reducers replayed on identical captured frames: A sRGB mean, B mean in linear light, C B weighted towards the
edge, D dominant colour (histogram), E blend of B and D, F Oklab-chroma mix. Distance in Oklab ΔE ×100.

- The matrix correction lowers the copy error for **all** reducers from 0.9–2.8 to 0.1–0.5 ΔE; it barely changes
  their order. Differences between reducers are much larger than what the matrix shifts.
- D is unstable: small colour changes flip the winning bin (shift up to 18 on patches, 43 on PQ motion). E damps that.
- B and C react evenly and are calm in time; on the SDR motion clip they are identical.
- Cost on the JVM (µs per frame, 128×72, upper bound on a loaded laptop): A 40, B 35, C 42, D/E 49, F 73.

### Blind A/B at the lamps — measured (subjective)

Method: same film excerpt twice as X and Y in random order, answer X / Y / same, assignment revealed at the end; two
calm excerpts from *Sintel* (Blender Foundation, CC BY 3.0: daylight roofs; a dark hut lit by fire), 4 rounds per
comparison, SDR only. No flashes in the material (dark clip: no frame-to-frame jump > 10/255; city: hard cuts ≤ 31/255,
≥ 1 s apart).

| Comparison | Votes | Same |
|---|---|---|
| matrix off / on | 1 : 1 | 2 |
| 64×36 / 128×72 | 2 : 1 | 1 |
| reducer A / B | 1 : 2 | 1 |
| reducer B / C | 1 : 2 | 1 |

No comparison was distinguishable. Production defaults were then chosen on objective grounds and cost: matrix on
(`f16-ext`, `mt5895` only), 128×72, reducer B. Observation during the test: in dark scenes very dark segments glowed
almost as bright as brighter ones; the cause is in the lamp path (codes sent as drive values), and it probably masked
the differences the test was meant to find. That observation led to `curve`.

## Engine: timing

### Step response offline

Method: `python -m ambientlightengine.tools.step_response` (ported from reference commit a296d40): real ambient effect
(`baseline`), real Device and real clock at 20 Hz, a procedural source delivering ALP frames on a 10 Hz grid (all edges
one colour), a fake driver collecting RGB8. floor 0.03, brightness 1, gain 1. t = 0 is the arrival of the step frame
on a tick boundary; tNN = first tick at which the stage reaches NN % of its own swing, interpolated between ticks (ms).
Black↔white and black↔red are identical (per channel).

| Config | Stage | Rising t10/t50/t90 | Falling t10/t50/t90 | First drive ≥ 5 % (rising) | ≤ 5 % (falling) |
|---|---|---|---|---|---|
| all | after slew | 50/250/450 | 50/250/450 | | |
| A: curve 1.6, tau 0.18 | EMA | 129/388/694 | 129/388/694 | | |
| | sent | 255/475/781 | 93/295/513 | 200 | 650 |
| B: codes, tau 0.18 | sent | 155/397/702 | 128/379/647 | 100 | 850 |
| C: curve 1.6, tau 0.10 | EMA | 98/324/544 | 98/324/544 | | |
| | sent | 205/405/594 | 67/239/438 | 150 | 550 |
| D: curve 1.6, tau 0.13 | EMA | 111/349/596 | 111/349/596 | | |
| | sent | 224/432/658 | 78/262/466 | 150 | 550 |
| R: curve 1.4, tau 0.10, floor 0.04 | sent | 184/388/583 | 74/258/457 | | |

Grey 25 % → 50 % (A): slew 13/63/125, sent 59/191/507; with tau 0.10 (C) sent 41/130/307. Row R comes from
`conformance/step_response.json` (same method, the accepted calibration).

Read:
- Slew (2/s, 450 ms to 90 %) carries most of a full step and stays (flash limit). The EMA adds about 250 ms at
  tau 0.18.
- curve 1.6 only shifts rising: +80 ms on t50/t90 against `codes`, first visible light (≥ 5 % drive) at 200 instead of
  100 ms. Falling gets faster with 1.6 (t50 295 instead of 379 ms).
- tau 0.10 saves about 190 ms on a full step (t90 594 instead of 781) and about 200 ms on small grey steps.
- Not included: tick phase (0–50 ms, mean 25), capture, network, and the lamp. These are computed responses, not
  optical measurements.

### Packet rate — measured

Live on the reference installation over 1608 s of video: right lamp 32153 frames computed = 22584 sent + 9569 skipped
as unchanged (14.05/s); left lamp 18736 sent + 13417 skipped (11.65/s). The clock computed 20.0/s with 0 dropped ticks.
The rate is 20 Hz minus dedupe of unchanged RGB8 frames: between two ALP frames slew and EMA keep moving, so the byte
changes in most ticks while the picture moves; a still picture lowers the rate. Not a scheduler fault and not
keepalive (≤ 1/s, only when nothing changes). Offline step: 25 of 40 ticks sent, then silence.

Not separable with today's counters (proposed, not built): sent split into changed vs keepalive; histogram of the
largest byte change per sent frame (1, 2–4, ≥ 5) to tell ±1 jitter from real motion; ticks with a new ALP frame vs pure
interpolation ticks.

### Resume after restart — measured

The reference engine, restarted while ambient ran on both lamps, resumed ambient on both about 2.3 s after the stop.
(The reference waited for its home-automation states; the daemon polls the lamps itself, `resume_wait`. The daemon's
resume has not run against a lamp.)

## Lamp: Govee H6076 behaviour — observed

From protocol exploration on the reference installation (details and status in [`hardware.md`](hardware.md)):
realtime (razer) is ignored in white-temperature mode; the lamp leaves realtime after about 60 s without frames,
repeating identical frames keeps it; the stretched frame shows N real stripes (7 confirmed, a 6-stripe flag looked
right); the segment-mode frame shows only the first colour; colour changes are followed visibly at 2, 3, 4, 5, 10, 20
and 30 fps; a single colour switches immediately (by eye); a 30–50 Hz red/blue alternation was close to triggering a
photosensitive reaction; LAN commands need about 150 ms between them; colour changes via LAN commands are hard jumps.

## Calibration acceptance — observed (subjective, live)

Live trials on the two lamps, one change at a time against the previous state, while watching films:

| Setting | Observation |
|---|---|
| `curve: codes` (drive = sRGB code) | dark segments almost as bright as brighter ones (code 20 vs 80 is 4× in drive, ~11.5× in light) |
| `curve: srgb` and `2.2` | lamps go fully dark on black; 2.2 hardly lights the room with two indirect lamps |
| `curve: 1.6` | visibly dimmer, darks separate |
| additive floor `f + (1 − f)·T`, 1.6 + 0.06 | lamps almost only white in a dark scene; brown cloth and a red coin lost (dark colours sit near 15 % light after the curve, 6 % white washes them out) → replaced by the fill-up floor |
| `1.6 / floor 0.03` (fill-up) | too dim for indirect lamps |
| **`1.4 / floor 0.04 / tau 0.10`** | accepted per lamp |

These are aesthetic choices for one placement. The lamp's real transfer curve has not been measured (block C in
[`measuring.md`](measuring.md)).

## Colour fidelity (open)

Finding (one photo of the lamps during a cartoon forest scene; the camera distorts, values are a tendency only): the
right edge of the picture was green/grey, the right lamp looked almost white with lavender, reddish at its foot.
Fields estimated from the photo, bottom → top: (41,50,42) (73,94,75) (98,120,85) (118,127,101) (88,106,84)
(115,128,139) (62,64,72). Real field values were not logged at the time.

Hypotheses, by weight, **none verified**:

1. **No sRGB → linear before the lamp.** Codes went out as drive values, the LEDs are assumed linear: channels move
   closer together, everything gets whiter. Example (98,120,85): G/B 1.4 as codes, 2.1 in linear light. Since then
   `curve` exists and an exponent of 1.4 is in use, but whether the H6076 is linear, has its own curve, or something in
   between is unmeasured.
2. **Very low values.** (41,50,42) at 50 % strength ≈ (10,12,10): the lamp probably no longer mixes cleanly there (red
   first) → reddish foot. Floor reflection is also possible.
3. **White point of the H6076.** Equal RGB looks bluish/lavender. Needs a per-channel `gain`, measured at the lamp.
   No gain has been measured or accepted yet.
4. **Camera.** The lamp was overexposed in the photo; live it is probably a little greener.

Partly addressed since then, still unverified: the sender's BT.601 decoding error (above) shifted colours on BT.709
material (green high), which may have contributed; it is corrected now.

Decided regardless of the outcome: no saturation boost ([`design-decisions.md`](design-decisions.md#d1-no-saturation-boost)).
Next step: log field and segment values, then test the hypotheses with fixed, slow colours (calibration blocks A–G).

## Not measured yet

- The lamp's transfer curve, white point, low-level mixing, global dimmer vs razer values, firmware smoothing,
  cross-talk between segments (calibration blocks A–G).
- Restore after realtime off, timeout without keepalive, concurrent commands during realtime, power cycle, routing
  across subnets (hardware plan A–E).
- End-to-end optical latency (screen and lamp in one high-speed video).
- Anything with WLED or Hue hardware; the H607C.
- This repository's daemon and drivers against any real lamp.

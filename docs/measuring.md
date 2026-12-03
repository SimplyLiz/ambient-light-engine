# How to measure

The tools and procedures behind [`measurements.md`](measurements.md), and the measurements still to do. Read the
rules first: several of these procedures drive real lamps, and lamps can flash.

## Rules

1. **Slow light only on hardware.** No strobing, no fast alternation. Large jumps at most 3 per second (WCAG 2.3.1);
   calibration runs are far slower (see the safety table below). A 30–50 Hz red/blue test on one lamp was close to
   triggering a photosensitive reaction; never repeat it.
2. **Explicit approval for every hardware run.** Whoever owns the installation approves each run. The calibration tool
   refuses to send without `--approved`.
3. **Nothing else drives the lamp.** Stop every effect on the lamp under test (`GET /api/devices`: state `idle`), and
   any automation or app that could send commands. Two controllers on one lamp fight.
4. **Compare one step against the previous state only.** Change one stage, look, decide, then the next. Never
   compare two changes at once and never against a remembered state from another session.
5. **Log everything** with a timestamp: every step the tools send, every observation. Use timeouts and an abort key.
6. **Relative, not absolute.** Without a colorimeter or spectrometer there are no xy, ΔE or cd/m² values; camera
   results compare steps of one session with identical settings.

## Tools

### `alp_sequence.py` (in `tools/`) — the test sequence

A deterministic ~75–80 s sequence: colour plates, cross-fades, gradients, dark scenes, noise, letterbox, pillarbox,
day → night, one hard cut between scenes of similar brightness. No flashes. Every scene is a function of time, side
and height; noise is seeded, so the same sequence gives the same numbers.

- `measure [--profile baseline cinema …] [--set smooth=1 …]` — offline through the ambient effect and the Device
  mapper at 20 fps: per scene luminance, saturation, largest change per second and settled jitter. A/B of profiles
  and stages without hardware.
- `send HOST` — act as an ALP sender (10 Hz). The receiver must allow the sender's address (`alp.senders` in the
  daemon config). If a real sender is live, the sequence waits (no takeover, by design).
- `video OUT.mp4` — the same sequence as a video (ffmpeg), bars included. The only way to test the whole chain
  including the sender's capture and letterbox detection.

### Step response — offline timing

`python -m ambientlightengine.tools.step_response` (in the daemon package): drives the real ambient effect, Device and
clock with a procedural 10 Hz source and a fake driver, and prints t10/t50/t90 per stage (`alp`, `slew`, `ema`,
`curve`, `floor`, `rgb8`) for configs A–D and R. `--trace A black-white` prints one trace. No network. Use it to
judge any change to slew, EMA, curve or floor before it reaches a lamp; `conformance/step_response.json` pins the
results.

### `govee_razer.py` (in `tools/`) — protocol exploration on one lamp

`probe` (standing rainbow, N colours, header variant), `wave` (travelling rainbow at a given fps), `flag`, `fire`,
`off`. Header variants: `stretch` (`BB 00 20 B0 01 N`, the engine's default), `seg` (`BB 00 FA B0 00 N`), and the two
with the real length field. Needs a host on the lamp's subnet and the lamp in RGB mode. Patterns stand still or move
slowly; large jumps at most 3 per second.

### `python -m ambientlightengine.tools.calibrate` — slow calibration plan (the reference's `govee_calibrate.py`)

Sends fixed, slow colours to one lamp through the engine's own Govee driver, so findings apply to what the engine
sends. `plan [BLOCKS]` prints the steps and total time and sends nothing. `run HOST --approved [BLOCKS] [--end R,G,B]
[--log FILE]` runs it and writes every step with a UTC timestamp to a JSONL log.

Safety limits (enforced by the plan, checked by tests):

| Rule | Value |
|---|---|
| Hold per step | ≥ 10 s; manual steps hold until Enter |
| Transition | linear ramp in sent values, ≥ 3 s |
| Rate | ≤ 64 codes/s per channel (a full swing ≥ 4 s, 8× slower than the engine's slew) |
| Jumps | none |
| Order | rising within a series, back only as a ramp; between blocks via dark grey |
| Abort (Ctrl-C) | 4 s ramp to black, then realtime off |
| End | ramp to `--end` (default 255,140,60), then realtime off. Set the lamp to the same colour beforehand so leaving realtime is not a jump. |

Blocks (all 7 segments equal except G; each block starts with black, which doubles as dark frame and as the test
whether razer black is really off):

- **A — primaries and secondaries.** R, G, B, C, M, Y, W at 255 and 128. Hue of each; additivity (R+G ≈ Y,
  R+G+B ≈ W?). A large W deviation hints at a white channel or current limiting.
- **B — greys and low saturation.** Grey 2…255, then the problem colours from the colour-fidelity finding
  (41,50,42), (98,120,85), (115,128,139), plus a warm and a cool near-grey. White point per level, the code below
  which mixing breaks down, whether low saturation turns white.
- **C — transfer curve per channel.** R, G, B alone at 1, 2, 4, 8, 16, 32, 64, 96, 128, 192, 255. Linear, power,
  sRGB-like? The core test for hypothesis 1 and for `curve`. The lowest visible step is the per-channel floor.
- **D — hue under dimming.** Orange, petrol, forest green, grey × 1, ½, ¼, ⅛, 1/16, as the Device multiplies before
  rounding. Does the hue hold or tip (rounding, a channel's floor, non-linearity)?
- **E — global dimmer vs razer (manual steps).** razer shows fixed grey 128, then petrol; the operator changes the
  lamp's own brightness 100 → 80 → 60 → 40 → 20 → 100 %. Does the brightness command scale razer colours? Does a
  command end the stream? Is a new realtime-on needed afterwards? The tool asks after each step and re-enables
  realtime if the stream is gone.
- **F — white channel (hypothesis).** W against the sum from A; razer white next to the lamp's own 6500 K and 2700 K
  (back to RGB mode afterwards); close-up of the diffuser at R, G, B, W. Without a spectrometer only hints.
- **G — cross-talk between segments.** One segment white 128, the rest black, segment 0 … 6 in turn; then lower half
  red / upper half blue, then red/green. Order (0 = bottom?), width of the mixing zone, light on the neighbour.
  Decides whether finer field counts help.

Full plan: 124 steps, a little over 27 minutes plus 18 manual steps. What follows from it (only lamp corrections, all in
the Device): C → linearisation per channel (`curve`, possibly a table); B → `gain`; B/C/D → per-channel minimum or
cut-off; E → whether strength stays in the values; G → information for spatial mapping.

### Android: probe and lab

- `AmbientLight.Config.probe` with `io.github.simplyliz.ambientlight.probe.CaptureLab` looks over the capture's shoulder:
  PixelCopy result and latency per copy, raw frames before the transfer (dumps), the active colour correction,
  evaluation cost, a summary line every 10 s. Leave it off in production.
- `android/lab/` (offline, JVM): generates synthetic clips (`generate`, `demo`), validates raw device dumps against
  the pattern JSON (code, grey and sRGB error per patch), replays dumps through the reducers (the E2 comparison: ΔE to truth,
  shift with/without correction, chroma, temporal hue stability) and reports metrics.
- Dropped frames: the decoder's `droppedBufferCount` per 10-s window, with and without capture, start window
  separately.
- Logcat tag `AmbientLight` (`adb shell setprop log.tag.AmbientLight DEBUG`) shows gate changes, seeks and a line every
  10 s.

### Monitors and counters

- `android/tools/alp-monitor.py` listens on 8131 and shows every ALP sender as a colour bar. It takes the port, so it
  cannot run next to an engine.
- Daemon `GET /health` and `GET /api/status`: ALP `received`, `invalid`, `refused`, per sender `frames`, `stale`,
  `fps_received`; clock `fps_computed`, `dropped`; per device `rendered`, `sent`, `unchanged`, `errors`, `fps_sent`;
  session `missed_polls`, `last_seen_s`. The chain is received (~10 Hz) → computed (20) → sent (≤ 20) → displayed
  (always null: only an optical measurement knows).

## A/B method

Live, not persisted (a restart restores the configuration):

```sh
curl -s localhost:8130/api/ambient -d '{"profile":"cinema"}'     # a profile
curl -s localhost:8130/api/ambient -d '{"smooth":true}'          # one stage (profile name gets a *)
curl -s localhost:8130/api/ambient -d '{"calibrate":false}'      # white balance off
curl -s localhost:8130/api/ambient -d '{"curve":1.4}'            # codes | srgb | exponent, all lamps
curl -s localhost:8130/api/ambient -d '{"curve":null,"floor":null,"tau":null}'   # back to per-lamp values
curl -s localhost:8130/api/ambient                               # current state
```

Always one stage against the state before it. For sender-side choices (capture size, matrix, reducer), use a blind
A/B: the same excerpt twice as X and Y in random order, answers X / Y / same, assignment revealed only at the end,
every answer written immediately with the assignment. Use calm material without flashes and alternate between a bright
and a dark excerpt. Four rounds per comparison were not enough to separate anything in the reference test; more
rounds or larger differences are needed.

## Camera method (relative measurements)

- Tripod, fixed framing, the whole lamp; a grey card lit by the lamp (an unlit card is useless).
- Everything manual and fixed: exposure time, aperture, ISO, white balance (a fixed value), focus. No HDR, night mode,
  scene AI or lens correction.
- RAW (DNG), decoded linearly (e.g. `rawpy` with `gamma=(1,1)`, `no_auto_bright=True`, `use_camera_wb=False`, fixed
  multipliers, 16 bit). ROI per segment, median per channel, minus a dark frame (razer black) at the same exposure.
- Expose so that white at 255 clips in no channel. For block C add a second exposure series with a known factor
  (e.g. +3 EV) and join them at a common step.
- Time reference: set the camera clock, or photograph the log terminal at the start. Two photos per step, from 3 s
  after the ramp ends.

## End-to-end latency (planned)

Single controlled transitions (black → white → black, ≥ 3 s apart) in a test clip; screen and lamp in the same
high-speed video (240 fps). Also a single jump 0 → 128 on the lamp alone, filmed at 240 fps, answers whether the
firmware smooths. No strobe patterns.

## Timing research (offline only)

Goal: calm but responsive cinema light, not gaming light. Reference is today's chain (slew 2/s → EMA → curve → floor →
gain); the step-response tool and the test sequence are the test bed. Measure t10/t50/t90, overshoot, byte changes per
second and flicker on a still picture. Candidates: separate EMA for luminance and chromaticity (cf. HyperHDR's YUV
interpolator); adaptive transition time without overshoot; a critically damped spring instead of the EMA; hysteresis
in float just before RGB8 quantisation against ±1 jitter (build the byte-change histogram first). Fixed rule for every
candidate: the flash limit (slew ≤ 2/s, tau ≥ 0.1) holds regardless of the interpolator and its domain, checked on the
final drive value, and nothing later (curve, gain, floor, profile change) may bypass it. No saturation boost.

## Hardware behaviour plan A–E (not executed)

Preconditions: the lamp is free (no engine, automation or app driving it), approval given, timeouts and an abort key,
a log file. Large jumps ≤ 3/s. Results go into [`hardware.md`](hardware.md) and into the driver's `restore` capability
(`unknown` → `self` / `device_reports` / `none`).

- [ ] **A. Restore after realtime off.** Start states: P1 RGB colour at 30 %, P2 white temperature 2700 K, P3 a built-in
  scene, P4 off. For each: read `devStatus`; realtime on, wait 1 s, 5 s of frames, realtime off; wait 3 s; read
  `devStatus` again and observe. Output: table of state before/after including brightness. Variant A2: stop sending
  instead of realtime off and wait for the timeout (see B).
- [ ] **B. Timeout without keepalive.** RGB state, realtime on, one frame, then nothing. Time until the lamp switches
  back (video, 1 s resolution), 3 repetitions. Expected about 60 s. Variants: identical frames every 20 s (does it stay
  on?); only realtime-on repeated without colour frames. Which state does it show after the timeout?
- [ ] **C. Commands during realtime.** Stream at 10 fps, then one at a time: colour command, brightness command, off,
  a colour change from the vendor app, razer frames from a second sender. Does realtime stay, end, ignore the
  command, resume with the next frame? Decides whether other controllers must be locked out.
- [ ] **D. Power cycle.** (1) Mains off/on during realtime: does it come back, in which mode, does it accept frames
  without a new realtime-on, how long until reachable? (2) `turn off` and `turn on` while frames keep coming.
  (3) Warm-up after reconnect (the driver assumes 1.0 s).
- [ ] **E. Sender host → lamp subnet.** From a host in another subnet than the lamps (e.g. a TV for direct mode):
  unicast reachability of UDP 4003; multicast scan (expected: no answer across subnets); unicast `scan` with a socket
  bound to 4002, and with another port; one `colorwc` unicast; then 30 s of razer frames and the loss rate compared
  with a host in the lamps' subnet. Note the router rules before; do not change them without the owner.

Hue Entertainment has no plan yet (no bridge wired); open questions are in [`hardware.md`](hardware.md#philips-hue-entertainment-planned-v02).

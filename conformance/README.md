# Conformance vectors

Golden vectors for the engine described in [`docs/spec/engine.md`](../docs/spec/engine.md). They were
generated from the **reference implementation** (the private installation the engine was extracted from,
`generated_by: "reference"`). Every implementation (the Python daemon, a later Kotlin direct mode, …) must
reproduce them. The daemon checks itself in `daemon/tests/test_conformance.py`, written as an independent
consumer that reads only the JSON.

```sh
python3 conformance/generate.py --daemon --check          # daemon vs. committed vectors
python3 conformance/generate.py --reference <ref-tree>    # regenerate (maintainers with the reference)
```

## Common format

Every file is one JSON object:

| Key | Meaning |
|---|---|
| `format` | `"ambientlightengine-conformance"` |
| `version` | `1`; a breaking change of the layout increments it |
| `suite` | file name without `.json` |
| `generated_by` | `"reference"` for the committed files |
| `description` | what the suite pins |
| `tolerance` | `float_abs: 1e-9` for floats, `bytes: "exact"` for RGB8 output |

Numbers are IEEE-754 doubles written with full round-trip precision. RGB8 values (`out`, `frames_after_step`,
`sent`) must match exactly. Implementations must therefore follow the operation order in the spec;
in particular `round()` is round-half-to-even (Python `round`, Kotlin `Math.rint`), and `x ** y` is `pow`.
Curve values are `"codes"`, `"srgb"` or a number (exponent). Colours in frames are sRGB 0..255; effect
samples are sRGB-coded 0..1. Time steps `dt` are seconds.

## Suites

### `mapping.json` – Device mapping and helpers

- `transfer[]`: `{curve, codes: [0..255], drive: [T(code/255)]}` for `srgb`, 1.4, 1.6, 2.2.
- `parse[]`: `{key: curve|floor|tau, input, value}` or `{…, error: true}` (input rejected).
- `points[]`: `{n, placement, points: [[x, y], …]}`, sample points of a lamp (`side`, `reverse`).
- `device[]`: `{device: {curve, floor, gain, brightness, tau, calibrate, segments}, steps: [{dt, colors, out}]}`.
  Create one Device with the parameters (points don't matter for `map`), then call `map(colors, dt)` for each
  step in order; `out` is the flat RGB8 list (3 × segments). Inputs include values outside 0..1 (they are
  clamped).
- `edge[]`: `{fields, y, at, at_linear, resample7}`: edge interpolation at heights `y` in sRGB and in linear
  light, and resampling to 7 fields.

### `calibration.json` – steady state per code

- `reference_calibration`: the values accepted on real lamps (curve 1.4, floor 0.04, tau 0.10), example only.
- `steady[]`: `{curve, floor, gain, brightness, tau, steps, dt, codes, out}`. For each code: a fresh Device
  (one segment), `steps` calls of `map([(c, c, c)], dt)` with `c = code/255`; `out[i]` is the last result.

### `ambient.json` – the Ambient effect

- `dt`, `points` (21 sample points: left lamp, right lamp, middle lamp, 7 segments each), `frames` (one per
  tick: the frame the source returns, `null` = no live sender).
- `profiles[]`: `{profile, tuning, samples, scene, gain}`. Create the effect with the profile, then per tick:
  set the source to `frames[k]`, `advance(dt)`, `sample(points)` → `samples[k]` (21 × RGB); `scene[k]` and
  `gain[k]` are the smoothed scene luminance (null before the first frame) and the adapt gain after the tick.
  The scenario covers settle, a full step, a 10 Hz strobe, sides/orientation, a field-count change (4 → 7),
  noise, top/bottom-only frames, a dark scene and the fade to IDLE.

### `step_response.json` – the full chain (reference a296d40)

`setup` describes the run (20 Hz clock, ALP 10 Hz, 4 fields per edge, left lamp, 7 segments, baseline,
brightness 1, gain 1, settle 3 s, 2 s after the step). `cases[]` per config (A–D from the reference table,
R = accepted calibration) and step (`black-white`, `white-black`, `black-red`, `red-black`, `grey25-50`,
`grey50-25`):

- `curve`, `tau`, `floor`, `from`, `to`, `channel` (largest step),
- `t` (end of each tick, from −0.1 s), `trace` per stage `alp`, `slew`, `ema`, `curve`, `floor`, `rgb8`
  (segment 0, that channel; `rgb8` = byte/255),
- `crossings_ms` per stage: `{"10"|"50"|"90": [first tick ms, interpolated ms]}` (spec "Step response"),
- `first_drive_5pct_ms` (first tick with drive ≥ 5 % rising / ≤ 5 % falling; only steps from/to black),
- `sent_after_step`, `ticks_after_step`, `frames_after_step` (every RGB8 frame handed to the driver after the
  step, deduplicated as in the spec).

### `session.json` – timing of the clock and of ALP arbitration

- `constants`: keepalive 1.0 s, max step 0.25 s, ALP timeout 1.0 s, ALP limits, Govee warm-up 1.0 s, fps 20.
- `clock[]`: `{effect: {stripes}, device, dt, ticks, sent}`: a static stripe pattern on a device with 1 s
  warm-up; `sent[k]` is the frame handed to the driver in tick k, or null (warm-up, unchanged within
  keepalive).
- `alp_parse[]`: `{datagram, bytes, result: "frame" | "stop" | null}` (receiver validity, see
  [`docs/spec/alp-v1.md`](../docs/spec/alp-v1.md) for the wire format; receivers accept up to 8192 bytes).
- `alp_receiver`: `timeline[]` of `feed` (datagram at time `now`, sender address irrelevant) and `current`
  (expected active frame `{src, seq, l}` or null), plus the final `stale` counter per sender.

## Not covered

- `Fire` uses a seeded Python PRNG; only its palette is engine behaviour. Fire is not conformance-bound.
- Session take/release/resume (driver commands, state file) is daemon behaviour without a reference
  counterpart; it is specified in the spec and tested in `daemon/tests/test_session.py`.
- Driver wire formats are tested per driver, not here.

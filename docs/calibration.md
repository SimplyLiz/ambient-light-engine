# Calibrating a lamp

What the per-lamp values do, in which order to set them, how to tune them live, and the values accepted on the
reference installation. Calibration corrects only the lamp (linearity, white balance, floor); it never adds
saturation and never touches the flash limit ([`design-decisions.md`](design-decisions.md)).

## The values

Per device under `calibration:` in the daemon config (exact domains in [`spec/engine.md`](spec/engine.md#4-calibration-values)):

| Key | Default | Range | What it does |
|---|---|---|---|
| `curve` | `codes` | `codes`, `srgb`, exponent (0, 4] | Transfer from the smoothed sRGB code to the drive value. `codes`: drive = code (bit-identical to the engine before `curve` existed). `srgb`: the sRGB EOTF (drive = linear light; right if the lamp is linear). Exponent p: code^p (between the two if the lamp has a curve of its own). |
| `floor` | 0 | 0..0.5 | Share of white the lamp never goes below. Fills up with white only where the brightest channel is below the floor; brighter colours stay untouched. Black becomes `255 · floor · gain · strength`. |
| `tau` | 0.18 s | 0.1..2.0 s | EMA time constant after the slew. Lower = quicker. 0.1 is the hard minimum (flash guard). |
| `gain` | (1, 1, 1) | each 0..1 | White balance per channel. Values ≤ 1: reduce the channels that are too strong. |

Order inside the Device, per tick: EMA on codes → `curve` → `floor` → `gain` × strength → `round()` to a byte. Strength
(the effect's `base`, 5..100 %) and `gain` therefore scale light, not codes: half strength is half light.

Rounding matters near black: a drive value below half a byte becomes 0 (off). With `srgb` code 20 at full strength
becomes byte 2, at half strength 1, and codes ≤ 8 at half strength become 0. The idle colour without a sender is
nearly black with `srgb` for the same reason.

Invalid values in the config are logged and replaced by the default (never below the limits); invalid values through
the API are rejected and change nothing.

## Before you start

- The lamp works with the engine: it is in RGB mode (a Govee H6076 ignores realtime frames in white-temperature mode;
  the engine's take sequence sets RGB before realtime), LAN control is enabled for it in the vendor app, and the daemon can bind the Govee status port (4002).
- `placement` is right first (`side`, `reverse`): with the test sequence, a red left / blue right picture must land on
  the correct lamps, segment 0 at the bottom unless `reverse`.
- Material: real films you know (a dark scene with a brighter spot, skin, brown and red objects, daylight), and
  `tools/alp_sequence.py send` for a repeatable sequence.
- One change at a time, against the state before it, in the light you actually watch in. Calibration depends on the
  placement: an indirect floor lamp beside the TV needs more light than a strip behind the screen.

## Procedure

Start an ambient effect on the lamps (`POST /api/effects/ambient {"devices": [...], "base": 70}`), then tune live.
Overrides apply to all lamps, are not persisted, and `null` gives each lamp its configured value back.

1. **curve.** Watch a dark scene with a brighter spot. If dark segments glow almost as bright as the bright ones, the
   lamp gets codes as drive (code 20 vs 80 is 4× in drive, about 11.5× in light). Try `srgb`, then exponents between
   (e.g. 2.2, 1.6, 1.4). Too high and the lamps go dark on black and hardly light the room.
   `curl -s localhost:8130/api/ambient -d '{"curve":1.4}'`
2. **floor.** If the lamp goes fully off on black and you want dimmed white instead, raise `floor` in small steps
   (0.02 … 0.06). Too much and dark scenes turn white: dark colours sit at a low drive after the curve and the white
   fill washes them out. `curl -s localhost:8130/api/ambient -d '{"floor":0.04}'`
3. **tau.** Lower for quicker reaction, higher for calmer light. It does not change the slew, which carries most of a
   full step's delay (450 ms to 90 %); tau 0.10 instead of 0.18 saves about 190 ms on a full step
   ([`measurements.md`](measurements.md#step-response-offline)). Below 0.1 is rejected.
   `curl -s localhost:8130/api/ambient -d '{"tau":0.10}'`
4. **gain (white balance).** Show neutral grey or white (e.g. a grey plate from the test sequence). If it looks bluish
   or lavender, lower blue (and red) a little; compare with `{"calibrate": false}` (white balance off) and back. `gain`
   has no live override: set it in the config and restart. Do this after `curve`, because the white point can shift
   with the drive level.
5. **Write it down.** `GET /api/ambient` shows what applies per lamp. Copy the values into each device's `calibration:`
   in the config; a restart restores the configuration and drops the overrides.

`POST /api/ambient {"curve": null, "floor": null, "tau": null}` returns to the per-lamp values at any point.

## Reference values

Accepted on the reference installation, per lamp, for two Govee H6076 floor lamps standing beside the TV and lighting
the room indirectly:

```yaml
calibration: {curve: 1.4, floor: 0.04, tau: 0.10}   # gain stays (1, 1, 1)
```

How they were reached (live, by eye, one change at a time): `codes` made dark segments as bright as bright ones;
`srgb` and 2.2 went dark on black and 2.2 barely lit the room; 1.6 dimmed visibly; 1.6 with floor 0.03 was too dim
for indirect lamps; an additive floor (`f + (1 − f)·T`, 0.06) washed dark colours to white and was replaced by the
fill-up floor. 1.4 / 0.04 / 0.10 was accepted while watching films. These are values for one placement and taste, not a
measured transfer curve: whether the H6076 drives its LEDs linearly (then `srgb` would be physically right) or has a
curve of its own is unmeasured (calibration block C in [`measuring.md`](measuring.md)). No white balance has been
measured yet.

Step response with these values (offline, rgb8 stage): rising t10/t50/t90 184/388/583 ms, falling 74/258/457 ms
(`conformance/step_response.json`, case R).

## Measuring instead of tuning by eye

The slow calibration plan (`python -m ambientlightengine.tools.calibrate`, ported from the reference's `govee_calibrate.py`) measures what a lamp
does with fixed codes: transfer curve per channel (C), white point and low-level mixing (B), hue under dimming (D),
the lamp's own dimmer against razer values (E), cross-talk between segments (G). Its results map directly onto these
keys: C → `curve` (possibly a per-channel table later), B → `gain`, B/C/D → `floor` or a per-channel minimum. It needs
explicit approval for every run and a camera procedure for anything beyond eyesight ([`measuring.md`](measuring.md)).

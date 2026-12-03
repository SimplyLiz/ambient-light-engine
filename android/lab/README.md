# Replay lab (`:lab`)

Offline comparison of ways to reduce a screen field to an edge colour, without a TV and without a lamp. Pure JVM.
It compiles the Android-free sources of `:ambientlight` (`EdgeColors`, `Transfer`, `ColorCorrection`,
`FieldReducer`, `field/**`) through a filtered `srcDir`; there is no copy of the algorithm. The library default
(`AmbientLight.Config.reducer`) is algorithm B (`LinearMean`), chosen after the blind A/B; algorithm A (sRGB mean of
the code values) stays available, bit-identical: `EdgeColorsGoldenTest` pins its output.

The lab describes, it does not pick a winner. Which algorithm looks better is decided by an A/B comparison on a
real screen and lamps.

## Run

All commands from `android/` (paths are relative to it):

```sh
./gradlew :lab:run --args="demo"                                  # synthetic clips 64x36 + 128x72, replay, report
./gradlew :lab:run --args="generate --out DIR --size 64x36,128x72,256x144"
./gradlew :lab:run --args="run --clips DIR --out DIR [--algos A,B,F] [--transfer PQ] [--layout 7,7,0,0] [--no-frames]"
./gradlew :lab:run --args="bench [--size 64x36,128x72,256x144]"
./gradlew :lab:run --args="validate --dumps DIR[,DIR] [--patterns DIR] [--detail]"   # raw capture dumps vs. pattern JSON
./gradlew :lab:run --args="e2 --dumps DIR[,DIR] --out DIR"        # A-F on the same dumps, uncorrected vs. corrected
lab/frames.sh VIDEO OUTDIR [64x36] [SDR|PQ|HLG] [START] [SECONDS]  # video -> clip (needs ffmpeg)
./gradlew :ambientlight:test :lab:test :lab:assemble
```

`demo` writes to `build/ambilight-lab/clips/<size>/<clip>/` and `build/ambilight-lab/report/<size>/index.html`
(open it in a browser; nothing external is loaded).

## Input

A clip is a directory of PNGs; file name order is time order, spacing 1/fps. Optional `clip.json`:
`{"transfer":"PQ","width":64,"height":36,"fps":10}` (defaults: SDR, PNG size, 10 fps); `--transfer` overrides it.
Pixels are taken as raw PixelCopy content before `Transfer`: the lab applies the curve like `Capture` does, then
`EdgeColors`. A `run` over a directory treats each subdirectory with PNGs as a clip. `frames.sh` uses ffmpeg's
`area` scaler, which is not the one PixelCopy uses; HDR comes out as PQ/HLG code values without tone mapping, so
pass the transfer.

Raw dumps from a device (`ambientlight-dump/1`, written by the capture probe in `io.github.simplyliz.ambientlight.probe`:
`run.json` plus `frame-*.png`) go to `validate` and `e2`. Synthetic clips (`Generator`, SDR, 10 fps):
static-patches, neon-on-black, skin-tones, bright-detail, fine-structure, gradient-pan, scene-cut,
letterbox-appear, object-across-edge.

## Output (per size)

- `<clip>/frames/fNNNNN.png`: the virtual light field, one per algorithm; each field glows as a soft light behind
  its edge section, added in linear light. White frames show the measured strips.
- `<clip>/timeline-X.png`: x = frame, y = fields (top field on top); colour = output; a white tick marks a cut.
- `metrics.csv`, `metrics.json`, `index.html`: pick a clip, step with slider or arrow keys, metric table below.

## Metrics

Colour differences are Oklab x100 (Ottosson 2020, dE_OK as in CSS Color 4; not CIE76/94/2000). Input is the 8-bit
sRGB output per field, white point D65, no model of the lamp. Rule of thumb: dE 1 is barely noticeable, from about
2 visible (not calibrated).

| Metric | Meaning |
|---|---|
| cut | the 16x9 block means change by more than 20 levels on average against the previous frame |
| hue_mean / p95 / max | sqrt(da^2 + db^2) per field between consecutive non-cut frames: hue and chroma restlessness |
| L_mean, Y_mean | mean Oklab L x100 and mean linear luminance of the output |
| peak_ratio_p99 / max | output Y / mean Y of the field (B = 1); above 1 means bright details; fields with Y < 0.002 ignored |
| response_frames | frames after a cut until the output is within 10 % of its final value (steps from dE 5); 0 for the stateless algorithms |
| spatial_dE | mean dE between neighbouring fields of the same edge |
| quant_noise | first frame plus 32x Gaussian noise (sigma 2 levels, before `Transfer`): std of each output channel |
| us_per_frame | median `EdgeColors.compute` time per frame, bar detection included |
| shift, dE_truth (`e2`) | dE between output without and with capture correction; for patch clips the distance to the output on the ideal image |

## Algorithms

| | Method |
|---|---|
| A | sRGB mean of the code values, rounded (production) |
| B | mean in linear light (sRGB EOTF table, mean, nearest sRGB code) |
| C | like B, weighted by distance d from the screen edge: w = 2^(-t/h), t = (d + 0.5)/depth, h = 0.35 |
| D | dominant colour: histogram over sRGB codes, 3 bit per channel; winner by pixel count x (1 + k x chroma); output = linear mean of its pixels, never brighter than the field's mean Y |
| E | linear mix of B and D by colour confidence c = clamp((share - 0.25)/(0.6 - 0.25)) |
| F | luminance = linear mean Y (as B); chromaticity = mean of the Oklab saturation vectors (a/L, b/L) weighted by L^2; out-of-gamut lowers only the chroma |

By construction D and E are more saturated than A once a field holds several colours, F more so with white pixels
present, B/C brighter with mixed light and dark. That touches the rule "no saturation boost" of the engine
(`README.md`): the lab shows it, the decision is made on hardware.

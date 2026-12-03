# Design decisions

Short records of the decisions that shape the engine, with the reasoning and the evidence behind them. Evidence
markers: **measured** (on the reference installation the engine was extracted from: Govee H6076 lamps, an Android TV
with a MediaTek MT5895 as sender), **measured offline** (the real code driven by a fake clock and fake lamp),
**upstream** (documented by a vendor or another project), **reverse-engineered**, **assumption**, **unknown**.
Numbers are in [`measurements.md`](measurements.md).

---

## D1. No saturation boost

**Decision.** Colours are taken as the source delivers them. The engine has one saturation stage (`accent`); it is
0 in every profile. It can still be set live for an experiment; it is never a default. The sender does not boost
either: its reducers average and do not weight output by chroma.

**Reasoning.** Commercial ambient systems are commonly tuned to look punchier than the picture (assumption; Hyperion's
own default `saturationGain` is 1.0, upstream). When the lamp looked wrong on the reference installation (whitish,
lavender), the probable causes were in the lamp path (no linearisation, white point, low-level mixing), not in the
source ([`measurements.md`](measurements.md#colour-fidelity-open)). Boosting would hide those errors instead of
fixing them, and it would make every later measurement of the lamp harder to read.

**Evidence.** Test `test_no_profile_boosts_saturation` (reference and daemon). The sender's YCbCr matrix correction
raises chroma on some material (PQ motion clip: Oklab chroma 8.5 → 10.4, measured), but it removes a decoding
error and never makes a colour more saturated than the video; it is not a boost.

## D2. Correct only the lamp

**Decision.** Corrections after ALP are limited to what the physical lamp gets wrong: transfer curve (`curve`), white
balance (`gain`), minimum light (`floor`), plus the user's strength. All of it lives in the per-lamp Device, after
the temporal stages. Capture errors are fixed in the sender, where the video's format is known.

**Reasoning.** A clean split at the ALP boundary ([`architecture.md`](architecture.md#the-alp-boundary-who-does-what))
lets each side be measured on its own: the sender against test patterns, the lamp against fixed codes. A correction
that tries to compensate both (e.g. "make it more colourful") is not measurable.

## D3. No gamma before slew

**Decision.** Slew and EMA run on sRGB-coded values. The transfer curve is applied after them, then floor, then gain
and strength. There is no configurable gamma.

**Reasoning.** sRGB codes are roughly perceptually uniform, so a limit in codes also brakes changes near black,
where a step that is tiny in linear light looks large. A root-like gamma (> 1 on the output side) before the limit
would enlarge steps near black. Strength and white balance multiply after decoding, so half strength is half light,
not 0.5^2.2. With `curve: codes` the expression is bit-identical to the reference before `curve` existed.

**Open (not decided).** Because the limit is on codes, a curve with exponent p makes the drive value near white
change up to p times faster than the code limit (the sRGB EOTF's slope at white is about 2.3). The EMA after it
softens this, but the rule "the flash limit holds on the final drive value" is a stated goal for any future
interpolator, not something the v0.1 engine checks.

## D4. Slew ≤ 2 per second, tau ≥ 0.1 s (flash safety)

**Decision.** In the ambient effect no channel changes by more than 2.0 full scale per second (a full swing takes
≥ 0.5 s, whatever profile or live tuning says; `slew` is clamped). The per-lamp EMA time constant is never below
0.1 s (invalid configuration falls back to the default, the API rejects it). Without a sender the fade is slower
still (0.4/s).

**What is measured.**
- A 30–50 Hz red/blue razer test on one lamp was close to triggering a photosensitive reaction (observed, reference
  installation, during protocol exploration). That is the origin of the rule.
- Offline: the full chain needs 450 ms for 90 % of a full swing from slew alone; slew carries most of the delay of a
  full step ([`measurements.md`](measurements.md#step-response-offline)).
- Tests: every profile and every stage against hard cuts; combined brightness of all lamps of one effect is bounded
  the same way, because each field is.

**What is reasoning.** WCAG 2.3.1 allows at most three flashes per second (upstream). With 2.0/s a full-amplitude
dark–bright–dark cycle takes ≥ 1 s. The EMA floor adds a low-pass after the slew so that fast small-amplitude
alternations that slew still permits (e.g. a strobing source) are attenuated further. 2.0 and 0.1 are judgement,
not values derived from a threshold.

**What it does not cover.** Red flashes at constant brightness (saturation changes), several bindings or other light
sources in the room together, the actual luminance of a lamp (the engine only knows 0..255), area thresholds of
WCAG/ITU-R BT.1702 for the light in the field of view. There is no detector for repeated flashes. It is a protective
measure, not a guarantee.

## D5. In-app PixelCopy instead of MediaProjection

**Decision.** The Android library copies the app's own video `SurfaceView` with `PixelCopy`. No screen capture.

**Reasoning and evidence.**
- PixelCopy sees the hardware video path: the copy shows the test pattern (not black, not UI), every 1080p copy
  differs from the previous one, the surface buffer stays 3840×2160 and the layer stays BT.2020 PQ, 0 dropped decoder
  frames at up to 4K60 HDR10 (measured, one TV).
- Screen capture via MediaProjection returns a black rectangle for video on the hardware overlay (4K, HEVC 10-bit,
  HDR, some Sony models) according to the Universal Ambient Light project (upstream). We did not measure
  MediaProjection ourselves.
- MediaProjection needs a user consent dialog and captures everything on screen; the in-app copy needs no
  permission.
- An earlier attempt with a Media3 `GlEffect` (passthrough, own FBO, PBO readback) dropped 4K playback to 12–16 fps
  even without any readback, delivered only 1080p to the panel and converted HDR to SDR (measured). Media3's GL path
  is the bottleneck on that SoC.

**Cost.** Only the embedding app's window is visible: no other apps, no system UI, nothing while paused or in a menu.
Secure (DRM) surfaces give no copy (platform behaviour; not tested with a real DRM source).

## D6. HDR decode in the sender

**Decision.** The sender converts PQ and HLG to sRGB (PQ EOTF, 203 nits as white per ITU-R BT.2408, brighter values
clipped, BT.2020 → BT.709 in linear light, sRGB curve). ALP carries sRGB only.

**Reasoning and evidence.** PixelCopy hands over PQ code values in BT.2020 as if they were sRGB (measured: a test
pattern patch arrives as 118,100,143; the same scene in SDR is 160,106,248; decoded 165,97,244). No bitmap format
gives tone-mapped or correctly decoded values (`f16-linear` linearises with the sRGB curve, BT.2020 bitmaps
re-convert the wrong values; measured). Only the sender knows the video's transfer, matrix and range (Media3
`colorInfo`). Keeping ALP sRGB-only keeps every receiver trivial and lets non-video sources speak it unchanged.
HLG uses a 1000-nit display and system gamma 1.2; not verified on a device.

## D7. ALP as JSON over UDP

**Decision.** One JSON object per UDP datagram, no handshake, no return channel, timeout 1 s, ≤ 1200 bytes per
datagram from senders.

**Reasoning.** Playback must never depend on the light: a sender fires and forgets on its own thread, a receiver can
restart any time, a lost stop is covered by the timeout. At 10 Hz and ~200 bytes the cost of JSON is irrelevant,
and a human can read it (`tools/alp-monitor.py` in `android/`). 1200 bytes avoid IP fragmentation on any path.
Receivers ignore unknown keys, so optional fields can be added without a version bump. Edges and field counts are
free, so lamps are not baked into the protocol.

**Cost.** No authentication: the receiver admits senders by source address (allowlist or private ranges only). A
host on the LAN that spoofs an allowed address gets through. This is a home-network boundary, not protection against
an attacker inside the LAN.

## D8. No Home Assistant dependency

**Decision.** The engine takes and releases lamps itself (status, on, RGB mode, brightness, realtime, restore) and
offers an HTTP control plane. Home Assistant is a client, not a requirement.

**Reasoning and evidence.** In the reference installation Home Assistant did the take, the guard ("lamp off") and the
resume. That coupled the engine to one integration that offers only one colour per lamp and holds the Govee status
port 4002 on its host: a scan from that host got no replies (measured). Resume also waited on Home Assistant's states.
A standalone engine has to own the lamp session anyway; anything that speaks HTTP can drive it.

## D9. Not built on Hyperion.ng or HyperHDR

**Decision.** Own engine, MIT, with its own drivers. Hyperion and HyperHDR are read as references (both MIT), not
forked or used as an output backend.

**Reasoning** (from a source-level comparison of Hyperion.ng, HyperHDR and Universal Ambient Light):
- Neither has Govee segment streaming (razer/DreamView). Hyperion's `LedDeviceRazer` is Razer Chroma. UAL drives Govee
  with `turn`/`colorwc` only, one colour per lamp (read in source).
- Their effects run over LED indices or a screen layout; procedural effects in room coordinates across mixed lamps
  do not fit their model.
- Per-lamp calibration on codes (curve/floor/tau with a hard slew limit) and measured step responses would have to
  be re-done inside a C++/Qt pipeline that applies its own gamma (Hyperion default 2.2, HyperHDR user gamma 1.5) and
  smoothing afterwards. Neutralising those is per-instance configuration and bit-identity is unverified.
- Using them as an output backend only works with Hyperion.ng (`color` with N·3 values); HyperHDR's `color` is one
  colour, per-LED input only via its raw UDP server, which still runs its calibration.
- A direct mode on Android exists only in UAL, whose PolyForm Noncommercial licence rules out reusing its code.

**Interop that was tried.** The Android library had a Hyperion flatbuffers sink (hand-written client, checked against
golden buffers, letterbox cropping). It was removed because nobody we know runs Hyperion and our own path does not
need it. It is kept on branch `hyperion-sink`.

## D10. Arbitration: first live sender wins; takeover between effects is seamless

**Decision.**
- ALP: of the live senders, the one that went live first keeps the light until it stops or is silent for 1 s. A
  second sender never takes over a live one; it waits.
- Lamps: a lamp belongs to exactly one binding. Starting another effect on a streaming lamp is a takeover: the new
  Device copies the old output and send bookkeeping, no restart, no jump. A later start during *preparing* wins.

**Reasoning.** Two video apps alternating on the same lamps would produce exactly the kind of flicker D4 is meant to
prevent, and "last sender wins" lets a forgotten background app grab the light. First-wins is predictable and needs
no priority configuration. Within the engine, a takeover must not re-run the take sequence (which blinks the lamp)
or reset the smoothing (which jumps).

## D11. Fixed 20 Hz clock, dedupe, no catch-up

**Decision.** One clock for all lamps at 20 Hz. Unchanged RGB8 frames are not sent (keepalive ≥ 1/s). Missed ticks
are folded into one larger `dt` (≤ 0.25 s), never sent as a burst.

**Reasoning and evidence.** 20 Hz gives the slew and EMA two steps per 10 Hz ALP frame, which is what smooths the
sender's rate. The Govee H6076 follows colour changes visibly from 2 to 30 fps (observed). Bursts after a stall
would look like a flash. Dedupe explains the observed packet rate (about 14/s instead of 20/s, measured) and keeps
the lamps in realtime mode (they leave it after about 60 s without frames, observed and reported upstream).

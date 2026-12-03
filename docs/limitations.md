# Limitations

What the engine and the sender library do not do, or do without proof. State: v0.1 in development.

## Not proven on hardware

- **This repository has never driven a real lamp.** The engine numerics are identical to the reference
  implementation (ported tests, `conformance/` vectors), and the reference ran on real Govee H6076 lamps. But the
  daemon's own Govee path (take with `turn`/`colorwc`/`brightness`, status polls, restore, resume) and its WLED packets
  have only run against fakes and unit tests.
- **WLED** has never been tested against a device; **H607C** is a profile from documentation; **Hue** does not exist
  yet (v0.2).
- **End-to-end latency** (picture change to lamp light) has never been measured optically. The step-response figures
  are computed offline and leave out capture, network and the lamp.
- **The lamp's transfer curve and white point** are unmeasured. The accepted calibration (curve 1.4, floor 0.04,
  tau 0.10) is a judgement by eye for one placement ([`calibration.md`](calibration.md)).

## Session and devices

- **Restore on release is unmeasured.** The daemon snapshots the lamp's state before taking it and reapplies it
  afterwards, best effort. Whether a Govee lamp returns to its previous colour, white temperature, brightness or scene
  by itself after realtime off is unknown (plan A in [`measuring.md`](measuring.md)). Expect visible mistakes, e.g. a
  wrong brightness, until it is measured.
- **Failure detection over UDP is limited.** `sendto` succeeds whether or not a lamp is there. Only "lamp reports off"
  (status poll every 5 s) ends an effect. No reply is reported (`missed_polls`, `last_seen_s`) but not acted on, because
  it is indistinguishable from a status port held by another program. A lamp unplugged at the wall is not detected,
  and without status polling (port 4002 taken) not even "switched off" is detected.
- **Other controllers are not detected.** If an app or automation changes a lamp's colour, brightness or white mode
  while the engine streams, the engine does not notice. What the lamp then does is unmeasured (plan C).
- **No displayed-state feedback.** The engine knows what it sent, never what the lamp shows (`displayed` is always
  null).
- **Govee needs port 4002** on the engine host for status, guard, resume and discovery; a Home Assistant Govee
  integration on the same host takes it.
- **Discovery** works only in the lamps' own subnet (multicast).

## Capture (Android library)

- **Only the embedding app's own window.** PixelCopy reads the app's video `SurfaceView`. No other apps, no system UI,
  no home screen, nothing while the app shows a menu or is paused (the engine then fades to its idle colour). A
  system-wide ambient light needs a different capture, with the overlay/DRM problems that brings.
- **Measured on one device.** PixelCopy seeing the hardware video overlay, the BT.601 decoding error and its
  correction, and the 0-dropped-frames results come from one Sony Bravia (MediaTek MT5895, Android TV 12). The matrix
  correction runs only there (`Build.HARDWARE == mt5895`) and only with `f16-ext` copies; other devices get no
  correction until measured.
- **DRM**: secure surfaces give no copy, the library sends nothing. Not tested with a real DRM source.
- **Not verified on a device:** HLG decoding, Dolby Vision, full-range video, tunnelled playback. `TextureView` is not
  supported.
- HDR highlights above 203 nits are clipped to white; there is no tone mapping.

## Protocol

- **ALP has no authentication.** Senders are admitted by source address (allowlist, or private ranges only). Anyone on
  the LAN who can spoof an allowed address can drive the light. A home-network boundary, not a security boundary.
- **No return channel.** A sender does not know whether anyone listens; a receiver cannot ask for anything.
- Only `l` and `r` drive the ambient effect directly; `t`/`b` are used only when both sides are missing.

## Engine

- **The flash limit is a protective measure, not a guarantee.** It bounds changes per channel in sRGB codes. It does
  not cover red flashes at constant brightness, several effects or other light sources together, the real luminance
  of a lamp, or area thresholds (WCAG, ITU-R BT.1702); there is no repeated-flash detector. With `curve` > 1 the drive
  value near white changes faster than the code limit (up to the exponent's factor, before the EMA) — whether the
  limit should be enforced on the final drive value is open ([`design-decisions.md`](design-decisions.md#d3-no-gamma-before-slew)).
- **The fire effect is not conformance-bound.** It uses a seeded Python RNG; a second implementation may look
  different. Only its palette is engine behaviour.
- **Live tuning is not persisted**; a restart restores the configuration. The ALP receiver state is not persisted
  either (idle until a sender is live again).
- **The HTTP control plane** is minimal (HTTP/1.1, one request per connection, `Content-Length` bodies only), binds to
  localhost by default and needs a token for anything else.
- **Direct mode** (engine inside the Android app) does not exist yet; arbitration between a daemon and a TV on the
  same lamps is an open design question.

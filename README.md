# AmbientLightEngine (working title)

Local-first, vendor-neutral real-time light engine: video-synchronised ambient light and procedural
room lighting across Govee, WLED and (soon) Philips Hue. No cloud, no telemetry, no Home Assistant
dependency – Home Assistant and other systems are clients of the public interfaces.

Status: v0.1 in development. Extracted from a private installation; that installation stays
untouched and is the reference the engine is measured against.

## Layers

```
Sources  ──frames──▶  Engine  ──device frames──▶  Drivers  ──▶ lamps
(ALP video edges,     (mapping onto points in      (Govee LAN razer, WLED DDP,
 procedural effects)   space, per-lamp calibration,  Hue Entertainment in v0.2)
                       slew, session)
                 ▲
           Control plane (HTTP): on/off, effect, tuning, status
           Hosts: daemon (Python, v0.1) · direct mode in an Android app (later)
```

## Layout

| Path | Content |
|---|---|
| `daemon/` | Python reference implementation: engine, sources, drivers, session, config, HTTP control |
| `android/` | Android library: in-app capture (PixelCopy), HDR10 decode, ALP sender |
| `docs/spec/` | Language-neutral specs: ALP v1 (wire protocol), engine/source/driver/session |
| `conformance/` | Golden vectors produced by the reference implementation; every other implementation must reproduce them |

## Documentation

| Document | Content |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Layers, the ALP boundary (sender vs. engine), data flow, timing, server and direct mode, what `conformance/` is for |
| [`docs/design-decisions.md`](docs/design-decisions.md) | Why: no saturation boost, lamp-only correction, slew/tau limits, PixelCopy, HDR in the sender, ALP, no Home Assistant, not Hyperion |
| [`docs/measurements.md`](docs/measurements.md) | Every measurement with method and numbers; colour-fidelity findings and open hypotheses |
| [`docs/measuring.md`](docs/measuring.md) | How to measure: tools, A/B method, camera method, calibration blocks A–G, hardware plan A–E |
| [`docs/calibration.md`](docs/calibration.md) | Calibrating a lamp: curve, floor, tau, white balance, live tuning, reference values |
| [`docs/hardware.md`](docs/hardware.md) | Capability matrix, protocol status (Govee, WLED, Hue), known behaviour, unknowns, network notes |
| [`docs/limitations.md`](docs/limitations.md) | What is not done or not proven |
| [`docs/spec/`](docs/spec/) | Normative: [ALP v1](docs/spec/alp-v1.md), [engine](docs/spec/engine.md) |

## Rules the engine keeps

- No saturation boost: colours are taken as the source delivers them; only the lamp is corrected
  (linearity, white balance, floor).
- No gamma before slew. Slew ≤ 2 full swings per second per channel, smoothing tau ≥ 0.1 s.

License: MIT.

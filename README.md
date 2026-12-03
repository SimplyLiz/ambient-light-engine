# AmbientLightEngine

A local-first, vendor-neutral real-time light engine. It drives Govee LAN lamps and WLED from one clock: as video
ambient light (an Android video app sends its picture's edge colours, the engine puts them on the lamps beside the
screen) and as procedural room lighting (fire, static stripes) in room coordinates.

- **For** people who build or run an Android video app and want their lamps to follow the picture, and for anyone who
  wants per-lamp calibrated realtime light on Govee or WLED without a cloud account or a home-automation stack.
- **Local-first:** no cloud, no telemetry, no account. Everything stays in the LAN.
- **Vendor-neutral:** the engine knows device families through drivers; the sender knows no lamp. Home Assistant,
  scripts and UIs are clients of an HTTP control plane, not dependencies.
- **Its own engine and protocol:** the sender speaks [ALP v1](docs/spec/alp-v1.md) (JSON over UDP), the engine speaks
  each lamp's native realtime protocol (Govee razer, WLED DDP). It is not built on Hyperion.ng or HyperHDR;
  [design decision D9](docs/design-decisions.md#d9-not-built-on-hyperionng-or-hyperhdr) says why.
- **Specified and pinned:** the engine is defined as text ([`docs/spec/engine.md`](docs/spec/engine.md)) and as golden
  vectors ([`conformance/`](conformance/README.md)) that every implementation must reproduce byte for byte.

License: MIT.

## Status (v0.1)

| Part | State |
|---|---|
| Python daemon: engine, ALP receiver, effects (`ambient`, `fire`, `pride`, configurable stripes), session, HTTP control | built, tested offline; numerics identical to the reference implementation (`conformance/`) |
| Android library `ambientlight`: PixelCopy capture, HDR10/HLG decode, edge fields, ALP sender, Media3 adapter | built; capture measured on one Sony Bravia (MediaTek MT5895, Android TV 12) |
| Govee LAN driver (razer realtime, H6076) | built; this repository's driver has **not yet run against a real lamp** |
| WLED driver (DDP, DRGB, DNRGB) | built from the published formats, unit-tested, never run against a device |
| Philips Hue Entertainment | planned for v0.2; the driver interface already has the hooks (`open()`/`close()`, handshake sessions) |
| Direct mode (engine inside the Android app, no extra host) | a goal, does not exist yet |

The measured numbers below come from the private installation this repository was extracted from (the reference
engine, same numerics, on one Sony Bravia and two Govee H6076 floor lamps), not from this repository's daemon on real
hardware. What is open or unproven is listed in [`docs/limitations.md`](docs/limitations.md).

## Architecture

```mermaid
flowchart LR
    subgraph TV["Android video app"]
        SV["Video SurfaceView"]
        LIB["ambientlight library<br/>(AmbientLight, Media3AmbientLight)"]
        SV -- "PixelCopy" --> LIB
    end

    subgraph D["ambientlightengine daemon"]
        RX["sources.alp<br/>Receiver"]
        PROC["sources.procedural"]
        FX["effects<br/>ambient, fire, stripes"]
        MAP["engine.mapper<br/>Device: EMA, curve, floor, gain"]
        RT["engine.runtime<br/>20 Hz clock, one owner per lamp"]
        SES["session<br/>SessionManager"]
        CTL["control<br/>HTTP control plane"]
        DRV["drivers<br/>govee, wled"]
        RX --> FX
        PROC --> FX
        FX -- "sample(points)" --> MAP
        MAP -- "RGB8" --> RT
        RT --> DRV
        SES --> RT
        SES --> DRV
        CTL --> SES
    end

    LIB -- "ALP v1, UDP 8131<br/>edge colours, 10 Hz" --> RX
    CLIENTS["Home Assistant, scripts, UIs"] -- "HTTP/JSON, TCP 8130" --> CTL
    DRV -- "razer, UDP 4003" --> GOV["Govee LAN lamps"]
    DRV -- "DDP 4048 / DRGB, DNRGB 21324" --> WLED["WLED"]
    DRV -. "planned v0.2, DTLS" .-> HUE["Hue Entertainment"]
    GOV -. "devStatus replies, UDP 4002" .-> DRV
```

The ALP datagram is the only contract between a video app and the engine: everything that needs the picture
(capture, its correction, HDR decode, letterbox detection, pixel mixing) happens in the sender; everything that needs
a lamp (smoothing, flash limit, lamp correction, session) happens in the engine. Neither side boosts saturation.
Details: [`docs/architecture.md`](docs/architecture.md).

### One ambient frame, picture to lamp

```mermaid
flowchart TD
    subgraph S["Sender: android/ambientlight, 10 Hz"]
        direction LR
        C1["PixelCopy of the SurfaceView<br/>128x72, f16-ext where available"]
        C2["ColorCorrection<br/>YCbCr matrix fix, measured devices only"]
        C3["Transfer<br/>PQ / HLG to sRGB, 203 nits = white"]
        C4["EdgeColors<br/>letterbox bars excluded, 15 % strips"]
        C5["FieldReducer: LinearMean<br/>7 fields per side, mean in linear light"]
        C6["Sender<br/>ALP datagram, at most 1200 bytes"]
        C1 --> C2 --> C3 --> C4 --> C5 --> C6
    end

    subgraph E["Engine: daemon, 20 Hz tick"]
        direction LR
        E1["Receiver<br/>validate, allowlist, first live sender wins, 1 s timeout"]
        E2["Ambient effect<br/>slew at most 2 full swings/s on sRGB codes"]
        E3["sample points<br/>side l / r, reverse, interpolate fields"]
        E4["Device.map<br/>EMA (tau at least 0.1 s), curve, floor, gain, strength"]
        E5["Runtime<br/>skip unchanged RGB8, keepalive every 1 s"]
        E6["Driver<br/>Govee razer frame / WLED DDP"]
        E1 --> E2 --> E3 --> E4 --> E5 --> E6
    end

    S -- "ALP over UDP 8131" --> E
    E --> L["Lamp"]
```

Two rules are hard limits in every implementation: no gamma before slew (smoothing runs on sRGB codes, the lamp's
transfer curve comes after), and slew at most 2 full swings per second with tau at least 0.1 s as a flash limit
([`docs/design-decisions.md`](docs/design-decisions.md)). The lamp is the only thing that is corrected.

### Lamp session

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> preparing: start(effect, base)
    preparing --> idle: stop
    preparing --> streaming: take done, warm-up 1 s
    streaming --> streaming: start(other effect), seamless takeover
    streaming --> idle: release (stop, guard, error, shutdown)
```

Taking a Govee lamp snapshots its state (`devStatus`), switches it on, sets RGB mode and full brightness, then turns
realtime on. Release turns realtime off and restores the snapshot best effort (restore is unmeasured). A lamp that
reports "off" is released without restore. Running effects are persisted and resumed after a restart if the lamp
still reports "on". Spec: [`docs/spec/engine.md` section 8](docs/spec/engine.md#8-session-lifecycle).

## Quick start: daemon

Python 3.11 or newer, PyYAML is the only dependency.

```sh
cd daemon
pip install .
cp examples/config.example.yaml config.yaml   # replace the 192.0.2.x placeholders and the sender allowlist
python -m ambientlightengine --config config.yaml --check
python -m ambientlightengine --config config.yaml
```

Or with Docker, from the repository root (host networking for UDP to the lamps, ALP in and Govee replies):

```sh
docker build -t ambientlightengine daemon
docker run --network host \
  -v $PWD/config.yaml:/config/config.yaml \
  -v ambientlightengine-state:/config/state \
  ambientlightengine
```

Ports: control 8130/tcp (localhost by default; bind wider only with a token), ALP 8131/udp, Govee status replies
4002/udp (must be free on the host). Govee lamps need LAN control enabled in the Govee Home app.

Start ambient light on two lamps, tune live, stop:

```sh
curl -s localhost:8130/api/effects/ambient -d '{"devices":["left","right"],"base":70}'
curl -s localhost:8130/api/ambient -d '{"curve":1.4,"floor":0.04,"tau":0.10}'
curl -s localhost:8130/api/stop -d '{}'
```

Config keys, the full HTTP API and the daemon's package layout: [`daemon/README.md`](daemon/README.md).

## Quick start: Android library

The library is not published to a Maven repository yet; build the AAR and add it to your app.

```sh
cd android
echo "sdk.dir=$ANDROID_HOME" > local.properties
./gradlew :ambientlight:test :ambientlight:assembleRelease   # AAR in ambientlight/build/outputs/aar/
```

JDK 21, minSdk 24, no runtime dependencies (Media3 is `compileOnly`, only for the optional adapter). With ExoPlayer:

```kotlin
val light = AmbientLight(
    AmbientLight.Config(
        source = packageName,                              // ALP `src`
        sinks = listOf(SinkConfig.Alp(host = "engine.example")),
    )
)
val binding = Media3AmbientLight(player, light)            // before the player's first frame
light.attach(playerView.videoSurfaceView as SurfaceView)
light.enabled = true
// ...
binding.release(); light.release()
```

Without Media3 the app reports play state, position, seeks and colour format itself. Lifecycle, capture settings
and limits: [`android/README.md`](android/README.md). To watch what a sender emits without an engine:
`python3 android/tools/alp-monitor.py`.

The library captures only the embedding app's own video window (no other apps, no system UI), and secure (DRM)
surfaces give no copy.

## Measured so far

On the reference installation (one Sony Bravia, MediaTek MT5895, Android TV 12; two Govee H6076 floor lamps;
reference engine). Methods and the full tables: [`docs/measurements.md`](docs/measurements.md).

- **Capture is free for playback on that TV:** 0 dropped frames in every window over 26 capture combinations
  (64x36 to 256x144, 1080p SDR and 4K HDR10). Copy latency p50 is bimodal per run, 4-13 ms or 19-43 ms.
- **Packet rate:** over 1608 s of video the clock computed 20.0 frames/s with 0 dropped ticks; after skipping
  unchanged frames 14.05/s and 11.65/s were sent to the two lamps.
- **Step response (computed offline, not optical):** with the accepted calibration (curve 1.4, floor 0.04,
  tau 0.10) a full rising step reaches 90 % of the lamp's drive value after 583 ms, a falling one after 457 ms.
  Capture, network and the lamp itself are not included; end-to-end optical latency has not been measured.
- **Resume:** the reference engine, restarted during ambient, resumed both lamps about 2.3 s after the stop.

## Repository layout

| Path | Content |
|---|---|
| [`daemon/`](daemon/README.md) | Python reference implementation: engine, sources, effects, drivers, session, config, HTTP control |
| [`android/`](android/README.md) | Android library `ambientlight` (capture, HDR decode, ALP sender, Media3 adapter) and the offline replay [`lab/`](android/lab/README.md) |
| [`docs/spec/`](docs/spec/) | Normative specs: [ALP v1](docs/spec/alp-v1.md), [engine](docs/spec/engine.md) |
| [`conformance/`](conformance/README.md) | Golden vectors from the reference implementation; every implementation must reproduce them |
| [`tools/`](tools/README.md) | Offline measurement (ALP test sequence, step response), Govee realtime tester, calibration plan |

## Documentation

| Document | Content |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Layers, the ALP boundary, data flow, timing, server and direct mode |
| [`docs/design-decisions.md`](docs/design-decisions.md) | Why: no saturation boost, lamp-only correction, flash limits, PixelCopy, HDR in the sender, ALP, no Home Assistant dependency, not Hyperion |
| [`docs/measurements.md`](docs/measurements.md) | Every measurement with method and numbers; colour-fidelity findings and open hypotheses |
| [`docs/measuring.md`](docs/measuring.md) | How to measure: tools, A/B method, calibration blocks, hardware plan |
| [`docs/calibration.md`](docs/calibration.md) | Calibrating a lamp: curve, floor, tau, white balance, live tuning |
| [`docs/hardware.md`](docs/hardware.md) | Capability matrix, protocol status (Govee, WLED, Hue), known behaviour, network notes |
| [`docs/limitations.md`](docs/limitations.md) | What is not done or not proven |

## Tests

From the repository root:

```sh
(cd daemon && python3 -m unittest discover -s tests -t .)   # offline, no lamps
python3 conformance/generate.py --daemon --check            # daemon against the golden vectors
(cd android && ./gradlew :ambientlight:test :lab:test)
```

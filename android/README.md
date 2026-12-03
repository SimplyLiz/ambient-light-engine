# Android library: `ambientlight`

Ambient light for Android video apps. It copies the picture from the app's video `SurfaceView` with PixelCopy and
sends it to one or more light engines at the same time:

| Sink | Sends | To |
|---|---|---|
| `SinkConfig.Alp` | the edge colours, as [ALP v1](../docs/spec/alp-v1.md) datagrams (UDP, port 8131) | AmbientLightEngine, or any ALP receiver |

The library knows no app, no player and no lamp. Package `io.github.simplyliz.ambientlight`, minSdk 24, no runtime
dependencies (Media3 is `compileOnly`, for the optional adapter).

## Build

```sh
cd android
echo "sdk.dir=$ANDROID_HOME" > local.properties   # gitignored
./gradlew :ambientlight:test :ambientlight:assembleRelease
```

JDK 21, Gradle wrapper included. The AAR lands in `ambientlight/build/outputs/aar/`.

## Using it in an app

```kotlin
val light = AmbientLight(
    AmbientLight.Config(
        source = packageName, // ALP `src`
        sinks = listOf(
            SinkConfig.Alp(host = "engine.example"),
        ),
    )
)
light.attach(surfaceView)   // the SurfaceView the decoder renders into
light.enabled = true
```

Everything on the main thread. Choose sinks with the list: one entry per output, any mix, each with its own network
thread, so a missing receiver never slows another or the playback.

### Lifecycle

- `enabled = false`, or no attached surface, means nothing runs: no thread, no copy, no socket. Turn it on in
  `onStart`/when the video starts, off in `onStop`.
- `detach(surface)` when the surface is destroyed; `attach` again for the next one.
- `release()` when the app is done. Every sink then says stop (ALP: a stop datagram).
- Frames flow only while the picture runs. Pause, buffering, end, error and seek send the stop; after a seek no
  colours go out until the first new frame is reported, so no colour of the old picture follows.
- Sending errors are only logged (logcat `AmbientLight`; more with `adb shell setprop log.tag.AmbientLight DEBUG`).
  A failed connection is retried every 5 s; playback never depends on a receiver.

### Telling it what the player does

Without Media3, report it yourself:

```kotlin
light.playing(isPlaying)
light.position(positionMs, speed)   // null for live
light.seeked(); light.frameRendered()
light.colorFormat(Transfer.PQ, YCbCrMatrix.BT2020, ColorRange.LIMITED)  // or light.transfer(Transfer.HLG)
```

### Media3 adapter

With ExoPlayer, `Media3AmbientLight` does the reporting (play state, position, speed, seeks, first frames, the
video's colour format). The app needs `androidx.media3:media3-exoplayer`; apps without Media3 never load the class.

```kotlin
val binding = Media3AmbientLight(player, light)   // right after the player, before its first frame
light.attach(playerView.videoSurfaceView as SurfaceView)
light.enabled = true
// …
binding.release(); light.release()
```

### Capture and colour

- Default copy 128×72 at 10 Hz (`hz` 2..30), as a float bitmap where the device allows it, with a YCbCr matrix
  correction for devices measured to decode with the wrong matrix.
- HDR10 (PQ) and HLG are decoded to sRGB (203 nits white); the edge means go out SDR-decoded.
- No saturation boost; colours are what the video delivers. Brightness, smoothing and lamp correction belong to the
  engine.
- `Config.probe` and `io.github.simplyliz.ambientlight.probe` are for measuring a device (latency, raw dumps); leave them off.

## Limits

- It captures **the app's own window only**. It cannot see other apps or the system UI, and it only works while your
  app shows the video.
- PixelCopy reads from the app's `SurfaceView` and, on the devices we measured (a Sony Bravia, MediaTek MT5895,
  4K60 HDR10), sees the hardware video overlay (measured on that one TV). That `MediaProjection` screen capture
  returns black there is not our measurement: the Universal Ambient Light (UAL) Android grabber documents a black
  rectangle for 4K/HEVC10/HDR video and some Sony models. Other devices and vendors can differ, so measure before relying on it.
- Secure (DRM) surfaces give no copy; the library then sends nothing. `TextureView` is not supported.
- No return channel: a sink does not know whether anyone listens.

## Monitor

`tools/alp-monitor.py` listens on 8131 and shows every ALP sender as a colour bar in the terminal (Python,
standard library only). It takes the port, so it cannot run next to an engine.

```sh
python3 tools/alp-monitor.py            # port 8131
python3 tools/alp-monitor.py --port 8132
```

## Replay lab

`lab/` is a pure-JVM module that replays clips and raw capture dumps through the edge colour algorithms and writes
an HTML report with metrics, without a TV or a lamp: [`lab/README.md`](lab/README.md).

# Measurement tools

Offline tools run against the `ambientlightengine` package in `../daemon` (no install needed; they fall back to the
checkout, or use `pip install ../daemon`). Python >= 3.11, standard library only. Tools that talk to a lamp take
host and model as arguments; nothing here discovers or addresses devices on its own.

| Tool | What |
|---|---|
| `alp_sequence.py` | Reproducible ~75 s ambient test sequence (colour plates, gradients, dark scenes, noise, letterbox, pillarbox, soft scene changes; no flashes). `measure` runs it offline through `Ambient` + `Device` for given profiles and prints per-scene luminance, saturation, largest swing per second and jitter (A/B without hardware). `send HOST` streams it as an ALP sender (10 Hz; the daemon must allow the sender). `video OUT.mp4` renders it for a TV (ffmpeg), the only way to test letterbox detection of a sender. |
| `govee_razer.py` | Govee LAN realtime tester for single lamps: standing/travelling rainbow, header variants, pride flag, fire, realtime off. `--model` selects the segment count. Set the lamp to an RGB colour first. |
| `python -m ambientlightengine.tools.step_response` | Offline step response table of the engine stages (in the daemon package, tested in `daemon/tests/test_step_response.py`). |
| `python -m ambientlightengine.tools.calibrate` | Slow calibration plan for a real lamp; refuses to send without `--approved` (in the daemon package). |

```sh
python tools/alp_sequence.py measure --profile baseline cinema
python tools/alp_sequence.py measure --profile baseline --set linear=1 accent=0.2
python tools/alp_sequence.py send 192.0.2.10 --loop
python tools/govee_razer.py --model H6076 wave 192.0.2.20 20 10
python -m unittest discover -s tools/tests
```

`measure` is deterministic (noise is seeded per frame with a stable hash), so numbers can be compared across runs
and machines. The Android replay lab is in [`../android/lab`](../android/lab/README.md).

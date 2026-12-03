# AmbientLightEngine daemon (Python reference, v0.1)

Runs the engine on a small always-on host: receives ALP edge colours from video apps, renders effects in
room coordinates, calibrates per lamp and streams to Govee LAN lamps (razer realtime) and WLED. No Home
Assistant needed; Home Assistant and anything else talk to the HTTP control plane below.

Spec: [`docs/spec/engine.md`](../docs/spec/engine.md) · ALP: [`docs/spec/alp-v1.md`](../docs/spec/alp-v1.md) ·
Golden vectors: [`conformance/`](../conformance/README.md)

## Run

```sh
pip install .                                     # Python >= 3.11, depends on PyYAML only
cp examples/config.example.yaml config.yaml       # replace the 192.0.2.x placeholders
python -m ambientlightengine --config config.yaml --check
python -m ambientlightengine --config config.yaml
```

Or with Docker (host networking: UDP to the lamps, ALP in, Govee replies on 4002):

```sh
docker build -t ambientlightengine daemon
docker run --network host -v $PWD/config.yaml:/config/config.yaml -v ambientlightengine-state:/config/state ambientlightengine
```

Ports: control 8130/tcp (localhost by default), ALP 8131/udp, Govee status replies 4002/udp (must be free on
the host: a Home Assistant Govee integration on the same host holds it, then status, guard, resume and
discovery are unavailable and the daemon says so in `/api/status`).

## Layout

| Package | Layer |
|---|---|
| `ambientlightengine.engine` | `field` (effects sample points), `mapper` (EMA, curve, floor, gain), `runtime` (clock, ownership), `placement` (points, per-lamp tone) |
| `ambientlightengine.effects` | `ambient` (ALP edges on lamps, tuning profiles), `fire`, `stripes` |
| `ambientlightengine.sources` | `alp` (receiver + sender allowlist), `procedural` (frames set by code) |
| `ambientlightengine.drivers` | `base` (interface, capabilities), `govee` (razer + LAN commands + status listener), `wled` (DDP, DRGB, DNRGB, JSON API) |
| `ambientlightengine.session` | take / release / guard / resume, state file |
| `ambientlightengine.config` | YAML loading and validation |
| `ambientlightengine.control` | HTTP control plane |
| `ambientlightengine.host` | daemon entry point (`python -m ambientlightengine`) |
| `ambientlightengine.tools` | `step_response` (offline step response table), `calibrate` (slow calibration plan for a real lamp; refuses to send without `--approved`) |

Offline measurement (test sequence through the effect, step response) and lamp testers: [`tools/`](../tools/README.md).

## Why no HTTP framework

The control plane is a few JSON routes. It runs on `asyncio.start_server` from the standard library, on the
same event loop as the engine clock and the UDP endpoints, so handlers touch engine state directly without
locks or thread hand-offs. `http.server` would put requests on other threads (every call into the session
would need `run_coroutine_threadsafe`); aiohttp/FastAPI would add dependencies (the reference needed
fastapi, uvicorn, pydantic, httpx, websockets) for nothing the API uses. Cost: about 100 lines, HTTP/1.1
with one request per connection and `Content-Length` bodies only, which is all the clients need.

## HTTP control plane

JSON in, JSON out. If a token is configured (`control.token_file` or env `AMBIENTLIGHTENGINE_TOKEN`) every request
needs `Authorization: Bearer <token>`; bind to anything other than localhost only with a token. Errors:
`{"error": "..."}` with 400 (invalid value, nothing changed), 401, 404 (unknown route/device), 405, 409
(e.g. strength without a running effect), 501 (driver cannot do that).

| Method and path | Body | Effect |
|---|---|---|
| `GET /health` | | `{ok, light: clock stats, alp: receiver stats}` |
| `GET /api/status` | | devices, ambient tuning, clock and ALP stats, whether the Govee status port is bound |
| `GET /api/devices` | | per device: name, effect, base, state (`idle`/`preparing`/`streaming`), tone, placement, health, last_seen_s, missed_polls, snapshot, caps |
| `GET /api/devices/{id}` | | one device |
| `POST /api/devices/{id}` | `{"effect": "ambient", "base": 60}` | start an effect on this device (strength 5..100 %) |
| | `{"effect": null, "restore": true}` | stop; `restore: false` leaves the lamp as it is (no realtime-off, no restore) |
| | `{"base": 30}` | change the strength of the running effect |
| | `{"on": true \| false}` | switch the lamp; a running effect ends first without restore |
| | `{"brightness": 1..100}`, `{"color": [r, g, b]}` | direct commands (end a running effect first) |
| `GET /api/effects` | | effect ids: `ambient`, `fire`, `pride`, plus `effects.stripes` from config |
| `POST /api/effects/{effect}` | `{"devices": ["left", "right"], "base": 60}` | one shared effect over several lamps (coupled: one fire, one ambient) |
| `POST /api/stop` | `{"devices": [...], "restore": true}` | stop the given (default: all) devices |
| `GET /api/ambient` | | `{tuning, calibrate, profiles, curve, floor, tau, lamps}`: `curve/floor/tau` are the live overrides (null = per lamp), `lamps` what applies now |
| `POST /api/ambient` | see below | live tuning, same semantics as the reference's `/api/ambient` |
| `POST /api/discover` | `{"timeout": 2}` | Govee multicast scan (same subnet only) |

`POST /api/ambient` accepts any combination of `{"profile": "cinema"}` (load a profile), single stages
(`linear`, `adapt`, `black`, `smooth`, `slew`, `calm`, `knee`, `level`, `accent`), `{"calibrate": false}`
(white balance off for A/B), `{"curve": "srgb" | "codes" | 1.4}`, `{"floor": 0.04}`, `{"tau": 0.10}` (overrides
for all lamps; `null` gives each lamp its configured value back). Everything is validated first, then
applied; nothing is persisted. Hard limits hold regardless: `slew` is clamped to 2, `tau` below 0.1 is
rejected. `accent` (saturation stretch) is 0 in every profile; it can be set live for experiments only.

Example:

```sh
curl -s localhost:8130/api/effects/ambient -d '{"devices":["left","right"],"base":70}'
curl -s localhost:8130/api/ambient -d '{"curve":1.4,"floor":0.04,"tau":0.10}'
curl -s localhost:8130/api/devices/left -d '{"effect":null}'
```

## Configuration

See [`examples/config.example.yaml`](examples/config.example.yaml) (every key, placeholders only). Devices are
keyed by their own `id`. Per device: `driver` (`govee` | `wled`), `host`, Govee `model` (`H6076` tested,
`H607C` documented but untested), WLED `protocol`/`leds`/`timeout`, `placement` (`side: l|r`, `reverse`) and
`calibration` (`curve`, `floor`, `tau`, `gain`). The calibration accepted on real H6076 lamps,
`curve 1.4, floor 0.04, tau 0.10`, is in the example as documented values; the defaults stay
`codes / 0 / 0.18` as in the reference. Invalid calibration values are logged and replaced by the default,
never below the limits.

## What is measured and what is not

- Engine numerics are identical to the reference (ported tests + `conformance/` vectors generated from it).
- Govee take/stream sequence matches what the reference did with Home Assistant, but the commands now come
  from the daemon itself (`turn`, `colorwc`, `brightness` over LAN); this path has **not run against a real
  lamp yet**.
- **Restore on release is UNMEASURED.** The daemon captures `devStatus` before taking a lamp and reapplies it
  afterwards, best effort. Whether Govee lamps keep or lose their previous state around razer is open
  (measurement plan A–E not executed).
- Device failure: only "lamp reports off" (status poll) ends an effect. No reply is reported, not acted on:
  over UDP it cannot be told apart from a busy status port. Power loss without status polling is not
  detected.
- WLED packets are built from the published formats and unit-tested, not tested against a device.
- Hue Entertainment is planned for v0.2: the driver interface already has `open()/close()` for a DTLS
  handshake, `session: handshake` and `group` for exclusive entertainment areas.

## Tests

```sh
cd daemon && python3 -m unittest discover -s tests -t .      # offline, no lamps, no network beyond loopback
python3 ../conformance/generate.py --daemon --check
```

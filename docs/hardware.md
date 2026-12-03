# Hardware

Which devices the engine drives, how well each protocol is known, how the devices behave, and what is still unknown.
Markers: **measured/observed** (reference installation), **upstream** (vendor or project documentation),
**reverse-engineered** (community, not vendor-documented), **assumption**, **unknown**.

## Capability matrix

| Device | Driver | Status | Segments | Rate | Session | Restore |
|---|---|---|---|---|---|---|
| Govee H6076 floor lamp | `govee` | tested on the reference installation (reference engine); this repo's driver not yet against a lamp | 7 (observed) | ≤ 20/s sent; changes followed at 2–30 fps (observed) | keepalive, leaves realtime after ~60 s without frames (observed) | `unknown` (unmeasured) |
| Govee H607C | `govee` | documented, untested | 13 (unverified: assigned by exclusion, never seen) | unknown | assumed as H6076 | `unknown` |
| WLED | `wled` | built from the published formats, unit-tested, never run against a device | configured LED count | unmeasured (the engine sends ≤ 20/s) | none; timeout byte in DRGB/DNRGB | `self` (WLED returns to normal mode after the timeout, upstream) |
| Philips Hue (Entertainment) | — | planned for v0.2; no bridge available for testing | channels of an entertainment area | ~25 Hz useful (upstream/community) | handshake (DTLS) | unknown |

The capability fields are defined in [`spec/engine.md`](spec/engine.md#7-driver-capability-model).

## Govee LAN

### Protocol status

| Part | Status |
|---|---|
| Discovery: multicast scan on port 4001, reply to port 4002 of the requester | upstream (Govee WLAN guide) |
| Commands on UDP 4003: `turn`, `brightness`, `colorwc` (RGB or kelvin), `devStatus` | upstream; JSON shapes as in community libraries |
| LAN control must be enabled per device in the Govee Home app | upstream (community docs) |
| Realtime "razer" (DreamView): `{"msg":{"cmd":"razer","data":{"pt":base64}}}`, payload `BB <len> <cmd> <data> <xor>`, `B1 01`/`B1 00` realtime on/off, `B0 <gradient> <N> RGB×N` colours | **reverse-engineered** (OpenRGB merge request, LedFx, SignalRGB plugins); not vendor-documented |
| ~1 minute without a colour frame ends realtime, lamp returns to its own effect | reverse-engineered (community) and observed (~60 s) |
| Length field | stretched mode uses a fixed `0x20` (as LedFx/SignalRGB); with the real length `2+3N` the lamp reacted, whether with stripes is unknown. The community author calls the length byte unclear. |
| Rate limit for razer | unknown (none documented). Commands: about 150 ms apart per lamp (observed, community). |

### H6076 behaviour (observed on the reference installation)

- **White-temperature mode ignores razer completely.** Set an RGB colour first (the take sequence does `colorwc`).
  Two test runs that started in 2700 K stayed mostly white.
- **Stretched frame** `BB 00 20 B0 01 N` shows N real stripes, bottom first; a static 6-stripe flag looked right,
  7 segments confirmed. Maximum stripe count unknown (~14 is hearsay).
- **Segment mode** `BB 00 FA B0 00 54` (84 LEDs, as in LedFx and an H6076 SignalRGB plugin) shows only the first colour
  on the whole lamp.
- A single colour (N = 1) switches immediately (by eye). Whether the firmware smooths is not measured (needs a
  high-speed camera).
- SignalRGB's `supportRazer 0` for the H6076 is misleading: it supports razer.
- Colour changes through LAN commands are hard jumps; no fade observed.
- Without new frames the lamp leaves realtime after ~60 s; repeating identical frames keeps it (the engine repeats
  at least every 1 s).
- A 30–50 Hz red/blue alternation was close to triggering a photosensitive reaction. Origin of the flash rules.
- Effects driven by commands and razer frames on the same lamp fight each other; one has to end the other.
- Whether the lamp's own brightness scales razer colours is **unknown**. The engine therefore sets brightness to 100 %
  at take and dims in the values.

### Unknowns (hardware plan A–E in [`measuring.md`](measuring.md))

- **Restore after razer.** `B1 00` is described as "back to the previous state"; whether that is the exact colour,
  brightness, white temperature or scene is unmeasured. The daemon snapshots `devStatus` before the take and reapplies
  it on release, best effort ([`spec/engine.md` §8.3](spec/engine.md#83-restore--unmeasured)).
- **Timeouts.** The ~60 s realtime timeout is observed, not timed systematically; behaviour after the timeout unknown.
- **Concurrency.** What a colour/brightness/off command, the vendor app or a second razer sender does to a running
  stream is unknown (assumption: last command wins and a command ends realtime).
- **Power cycle.** Whether a lamp re-enters realtime after a power cut without a new `B1 01`, and its warm-up after
  reconnect (the driver assumes 1.0 s), are unknown.
- **H607C** multi-colour razer: unknown.

### Failure detection

UDP `sendto` does not fail when a lamp is off or gone. The engine only knows "lamp reports off" from `devStatus`
polls (every 5 s while streaming); no reply is counted (`missed_polls`) but not acted on, because it cannot be told
apart from a status port held by another program. A lamp switched off at the wall is not detected unless it answers
"off". See [`limitations.md`](limitations.md).

## WLED

- DDP on UDP 4048 (10-byte header, data type RGB, push flag on the last packet, 480 LEDs per packet), or WLED UDP
  realtime DRGB (≤ 490 LEDs) / DNRGB (with start index) on UDP 21324, byte 1 = timeout in seconds (upstream: WLED
  UDP realtime documentation; the DDP port is from the DDP specification and WLED practice, not on those pages).
- After the timeout WLED returns to its normal mode by itself (restore built in). At realtime start all LEDs are black
  (upstream).
- The JSON API stays usable in parallel for on/off/brightness/status.
- Status in this repo: packets built from the published formats and unit-tested; never sent to a device.

## Philips Hue Entertainment (planned, v0.2)

What a driver needs (from open-source implementations; the official documentation needs a developer login and was
not read):

| Point | Status |
|---|---|
| Bridge v2 (square) or Pro | upstream (community implementations) |
| Pairing: link button, register with `generateClientKey=true` → application key + client key (PSK) | upstream (community) |
| An entertainment configuration must exist (Hue app or CLIP v2 `entertainment_configuration`) | upstream |
| Start/stop: CLIP v2 `PUT .../entertainment_configuration/{id}` with `action: start/stop`, then DTLS | upstream (community) |
| Transport: DTLS 1.2, PSK, `TLS_PSK_WITH_AES_128_GCM_SHA256`, UDP 2100; identity = application key, PSK = client key | upstream (community) |
| Frame: HueStream v2 header, sequence, colour space, configuration id, 7 bytes per channel (id + 3×16 bit) | upstream (community); byte layout to be checked against the official docs |
| Rate: bridge accepts ~50–60 Hz, radio forwards ~25 Hz; send 25 Hz | upstream (community) |
| One active entertainment area per bridge; its lights are locked for REST while streaming | upstream (community) |
| Stream ends a few seconds after the last packet; keep sending unchanged frames | upstream (community) |
| State after stop | unknown |
| Latency over Zigbee | unknown (assumption: 100–200 ms) |
| Channel limit per area (10 vs 20) | unknown |

Python has no DTLS in the standard library; candidates are a pure-Python implementation on `cryptography`,
`python-mbedtls`, or an OpenSSL subprocess. On Android, BouncyCastle (`bctls`) supports DTLS-PSK. The driver interface
already has `open()`/`close()` for the handshake, `session: handshake` and `group` for the exclusive area.

## Network

- **Govee discovery is multicast and stays in its subnet.** If the lamps live in a separate IoT subnet and the engine
  host in another, scanning does not work unless the router forwards multicast (IGMP proxy, mDNS/SSDP reflector).
  Configure lamps by address (static DHCP lease or hostname).
- **Unicast across subnets works** if the firewall allows engine → lamp UDP 4003 (upstream, community reports). Replies
  (`devStatus`, `scan`) always go to port 4002 of the sender; a stateful firewall only treats them as replies if the
  request also came from port 4002 (assumption). Pure razer streaming needs no reply.
- **Port 4002 must be free on the engine host.** A Home Assistant Govee integration on the same host binds it; then
  status, guard, resume and discovery are unavailable (measured: a scan from such a host got no replies). The daemon
  reports this in `/api/status`.
- **Hue** discovery needs mDNS (`_hue._tcp`) or the vendor's cloud discovery endpoint; a fixed address avoids both.
- **ALP** is unicast UDP 8131 from the video device to the engine; it crosses subnets if routed. The receiver admits
  only allowlisted or private source addresses.
- **Direct mode** (engine on the TV) inherits all of this: static lamp list, no scan across subnets, Hue pairing
  secrets on the TV, and never a daemon and a TV on the same lamp at once. A TV in standby loses the network; lamps
  then fall back after their own timeout (Govee ~60 s).

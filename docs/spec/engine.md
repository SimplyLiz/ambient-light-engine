# AmbientLightEngine engine specification (v0.1)

Language-neutral description of the engine: frames, sources, effects, per-lamp mapping and calibration,
the clock, the driver capability model and the session lifecycle. Precise enough to write a second
implementation (e.g. Kotlin for a direct mode) that reproduces the golden vectors in
[`conformance/`](../../conformance/README.md). The Python daemon (`daemon/ambientlightengine`) is the reference
implementation of this text; where this text and the vectors disagree, the vectors win and this text is a bug.

Key words MUST, SHOULD, MAY as in RFC 2119. All arithmetic is IEEE-754 double. `clamp(v, a, b)` =
`max(a, min(b, v))`. `round()` is round-half-to-even. `**` is `pow`.

## 1. Pipeline

```
Source ──Frame──▶ Effect ──sample(points)──▶ Device.map ──RGB8──▶ Driver ──▶ lamp
 (ALP, procedural)  (ambient, fire, stripes)   (EMA, curve, floor,     (Govee razer, WLED, …)
                                                gain, brightness)
            Runtime: one clock, one owner per lamp     Session: take, release, guard, resume
```

Rules every implementation MUST keep:

1. **Slew ≤ 2.** In the ambient effect no channel of the shown (sRGB-coded) value changes by more than
   `SLEW · dt` per tick, `SLEW = 2.0` full scale per second, whatever the profile or live tuning.
2. **tau ≥ 0.1 s.** The per-lamp smoothing time constant is never below `MIN_TAU = 0.1`.
3. **No gamma before slew.** The temporal step (slew) and the smoothing (EMA) run on sRGB-coded values.
   Any transfer curve is applied after them (`curve`, §5). There is no configurable gamma.
4. **No saturation boost.** Colours are taken as the source delivers them. Every profile has `accent = 0`.
   Only the lamp is corrected (curve, white balance, floor).

## 2. Frames and sources

A **frame** is `{src: string, seq: int, hz: number, edges: {l?, r?, t?, b?}, pos?: int}`; each edge is a
list of 1..64 colours `[r, g, b]`, integers 0..255, sRGB-coded. `l` and `r` run bottom → top, `t` and `b`
left → right.

A **source** offers `current() → Frame | null` (pull). Two sources exist:

- **ALP receiver.** Wire format and sender rules are normative in [`alp-v1.md`](alp-v1.md) and not repeated
  here. Receiver-side behaviour pinned by `conformance/session.json`:
  - Validity: datagram ≤ `MAX_BYTES = 8192` bytes, UTF-8 JSON object, `alp == 1`, `src` non-empty string
    ≤ 200 chars, `seq` integer (not boolean). Stop: `stop == true`. Frame: `0 < hz ≤ 120`, `edges` object,
    every present edge of `l, r, t, b` a non-empty list of ≤ 64 integer triples in 0..255, at least one edge.
    `t` (timestamp) is not required by the receiver (senders MUST send it, receivers MAY ignore it).
    Unknown keys are ignored. Anything else is dropped and counted as invalid.
  - Per sender (`src`): state `{seq, live, since, at}`. A sender is *alive* if `live` and `now − at ≤ TIMEOUT`
    (`TIMEOUT = 1.0` s). If alive and `msg.seq ≤ seq`: stale, dropped. Otherwise `seq, at := msg.seq, now`.
    A stop sets `live := false` and clears the frame. A frame on a sender that was not alive sets
    `since := now` (went live). The frame becomes the sender's current frame.
  - `current(now)`: senders whose `now − at > TIMEOUT` become not live. Of the live senders the one with the
    smallest `since` wins (**first live sender keeps the light**; a second sender never takes over a live one).
  - Allowlist: with a host list, only source addresses the hosts resolve to (re-resolved every 60 s; a
    resolution failure keeps the previous set). Without a list: only private, loopback and link-local
    addresses. Up to 32 senders are tracked; senders silent for > 60 s are forgotten when room is needed.
- **Procedural source.** An in-process source whose frame is set by code (tools, tests, generators). Same
  interface. Procedural effects (fire, stripes) need no source.

## 3. Effects and sample points

An effect has `advance(dt)` (called exactly once per tick for the effect, before sampling) and
`sample(points) → [RGB]` (RGB = three doubles 0..1, sRGB-coded drive values).

**Points.** A lamp with `n` segments samples `column(n, x) = [(x, (i + 0.5)/n) for i in 0..n−1]` (bottom → top).
`x = −1` for `side: l`, `+1` for `side: r`, `0` otherwise. `reverse: true` maps each `y` to `1 − y`
(segment 0 on top). Pinned by `mapping.json/points`.

**Stripes** (static): colours `c[0..m−1]` bottom → top, `sample(x, y) = c[clamp(floor(y·m), 0, m−1)] / 255`.

**Fire**: procedural, randomised; not conformance-bound (implementations MAY differ).

### 3.1 Ambient effect

State: `left`, `right` = lists of shown colours (sRGB 0..1), initially `[IDLE]`; `scene` (null), `gain` (1).
Constants: `SLEW = 2.0`, `IDLE_SLEW = 0.4`, `IDLE = (0.08, 0.04, 0.12)`, `SCENE_TAU = 1.5`, `GREY = 0.18`,
`DARK = 0.02`, adapt gain limits `(0.6, 1.6)`.

Helpers (sRGB ↔ linear): `lin(c) = c/12.92 if c ≤ 0.04045 else ((c+0.055)/1.055)**2.4`;
`srgb(c) = clamp(c,0,1); c·12.92 if c ≤ 0.0031308 else 1.055·c**(1/2.4) − 0.055`;
`luma(c) = 0.2126 c0 + 0.7152 c1 + 0.0722 c2` (on linear values).

`advance(dt)`:

1. `f = source.current()`. If null: `left := step(left, [IDLE]·len(left), IDLE_SLEW·dt)`, same for right; done.
2. `s = mean over all fields of all edges l,r,t,b of luma(lin(v/255))` (0 if none).
   `scene := s` if null else `scene + (s − scene)·min(1, dt/SCENE_TAU)`.
3. Targets `(L, R)` = edges `l`, `r` divided by 255; a missing side takes the other; if both are missing,
   one field = per-channel mean of all `t` and `b` fields.
4. `gain := 1`. If the tuning is *processing* (`accent ≠ 0 or adapt ≠ 0 or black ≠ 0 or level ≠ 1`):
   `gain := adapt_gain(scene, adapt) · level` and every target field `c := process(c)`:
   `x = lin(c)`; `x = black_level(x, black)`; `x = accentuate(x, accent)`; `x = fit(x·gain)`; `c = srgb(x)`.
   - `adapt_gain(s, k)`: 1 if `k ≤ 0` or `s ≤ 0`; else `g = (GREY/s)**k`, if `s < DARK` then `g = min(g, 1)`,
     result `clamp(g, 0.6, 1.6)`.
   - `black_level(x, b)`: unchanged if `b ≤ 0`; `y = luma(x)`, `k = 0 if y ≤ b else min(1, (y−b)/b)`, `x·k`.
   - `accentuate(x, a)`: unchanged if `a ≤ 0` or `max(x) ≤ 0`; `y = luma(x)`,
     `k = 1 + a·(max−min)/max`, `o = y + (x−y)·k`; if `min(o) < 0`: `s = y/(y−min(o))` (0 if `y ≤ min(o)`),
     `o = y + (o−y)·s`; then `fit(o)`.
   - `fit(x)`: if `max(x) > 1` divide by `max(x)`, else clamp each at ≥ 0.
5. `left := stepper(left, L)`, `right := stepper(right, R)` with `stepper = step_adaptive` if `smooth`
   else `step_fixed`.

Steps (per field, per channel; if the shown list has another length than the target, it is first
resampled to the target length, so the field count can change without a jump):

- `step(shown, target, d)`: `s + clamp(t − s, −d, d)`.
- `step_fixed`: `step(shown, target, min(slew, SLEW)·dt)`.
- `step_adaptive`: `cap = min(slew, SLEW)·dt`; per field `δ = max_j |t_j − s_j|`,
  `τ = calm·max(0, 1 − δ/knee)`, `k = 1 if τ ≤ 0 else 1 − exp(−dt/τ)`, `s + clamp((t − s)·k, −cap, cap)`.
- `resample(fields, n)[i] = at(fields, (i + 0.5)/n)`.

`sample(points)`: interpolator `ip = at_linear` if `linear` else `at`. `x < 0 → ip(left, y)`,
`x > 0 → ip(right, y)`, `x = 0 →` blend of both at 0.5 (in linear light if `linear`).
`at(fields, y)`: `n = len`, `p = clamp(y·n − 0.5, 0, n − 1)`, `i = min(floor(p), n−2)` and `f = p − i` if
`n > 1` else `i = 0, f = 0`; result `a + (b − a)·f` with `a = fields[i]`, `b = fields[min(i+1, n−1)]`.
`at_linear`: same indices, `srgb(lin(a) + (lin(b) − lin(a))·f)` per channel.

Note the temporal step is in sRGB codes even with `linear` on (rule 3): a step near black in linear light
would be a much larger jump in sRGB.

### 3.2 Tuning and profiles

Fields and limits (enforced on every change): `linear` bool, `accent` 0..0.5, `adapt` 0..1, `black` 0..0.1,
`smooth` bool, `slew` 0.1..`SLEW`, `calm` 0..2 s, `knee` ≥ 0.01, `level` 0.05..1. Changing a stage of a
profile marks the name with `*`. Profiles (all with `accent = 0`):

| profile | linear | adapt | black | smooth | slew | calm | knee | level |
|---|---|---|---|---|---|---|---|---|
| baseline | no | 0 | 0 | no | 2.0 | 0.4 | 0.15 | 1.0 |
| cinema | yes | 0.3 | 0.008 | yes | 2.0 | 0.5 | 0.15 | 1.0 |
| vivid | yes | 0.2 | 0.004 | yes | 2.0 | 0.3 | 0.15 | 1.0 |
| night | yes | 0.5 | 0.012 | yes | 1.2 | 0.8 | 0.15 | 0.5 |
| gaming | yes | 0 | 0.004 | yes | 2.0 | 0.12 | 0.08 | 1.0 |

Tuning changes apply live to running effects (no jump: the slew still limits the change).

## 4. Calibration values

Per lamp, validated on input (invalid values from configuration are reported and replaced by the default;
invalid values from the control plane are rejected and change nothing):

| key | domain | default | meaning |
|---|---|---|---|
| `curve` | `"codes"`, `"srgb"`, or exponent `p` in (0, 4]; `p = 1` → `"codes"` | `"codes"` | transfer from smoothed code to drive |
| `floor` | 0..0.5 | 0 | share of white the lamp never goes below |
| `tau` | 0.1..2.0 s | 0.18 | EMA time constant (0.1 is the flash guard) |
| `gain` | 3 × 0..1 (clamped) | (1, 1, 1) | white balance |

A live override of `curve`/`floor`/`tau` MAY replace the per-lamp values for all lamps; clearing it
restores each lamp's own value. Overrides are not persisted.

**Reference calibration** accepted on two real Govee lamps (one H6076, the other probably the same model): `curve 1.4, floor 0.04, tau 0.10` (example
values, not defaults).

## 5. Device mapping

State per lamp: `out` = one RGB per point, initially black; parameters `brightness` (clamped to 0..1 on use),
`tau`, `gain`, `calibrate` (false = gain (1,1,1)), `curve`, `floor`. `map(colors, dt) → RGB8 list`:

```
k = 1 − exp(−dt / tau)
T = identity if curve == "codes" else (srgb_eotf if curve == "srgb" else c ↦ c**curve)
for each point i, channel j:
    out[i][j] += (clamp(colors[i][j], 0, 1) − out[i][j]) · k          # EMA, sRGB codes
    v[j] = T(out[i][j])                                                # curve after slew and EMA
if floor ≠ 0:  w = max(0, floor − max_j v[j]);  v[j] += w               # fill with white up to floor
byte[j] = round(255 · v[j] · g[j] · brightness)                        # g = gain if calibrate else 1
```

`srgb_eotf` is `lin()` from §3.1. The result is a flat list, 3 bytes per point, bottom → top.
On a takeover by another effect, a new Device copies `out` (if the point count matches) and the send
bookkeeping from the old one: no jump, no restart. Pinned by `mapping.json`, `calibration.json`.

## 6. Clock (Runtime)

One clock for all lamps, `fps = 20` (calibrated value; `dt = 0.05`).

- **Ownership.** A lamp belongs to exactly one binding (effect + lamps). Binding a lamp that is already owned
  is a takeover (§5). Binding an unowned lamp calls the driver's `start()` and sets `ready_t = t + warmup`.
- **Tick(dt):** `t += dt`. For each binding: evaluate the guard per lamp (false → release with reason
  `guard`); `advance(dt)` once; for each lamp with `t ≥ ready_t − 1e-9`: `raw = map(sample(points), dt)`.
  If `raw == last` and `t − sent_t < KEEPALIVE` (`KEEPALIVE = 1.0` s): skip (counted `unchanged`). Else
  `show(raw)`; on success `last, sent_t := raw, t`; a `false` return is counted as error, the lamp stays
  bound. An exception in an effect releases its lamps (`error`), one in a driver releases that lamp.
- **Scheduling.** Ticks at `period = 1/fps` on a monotonic clock. A missed deadline is not caught up: the
  missed ticks are counted `dropped`, and the next tick gets one larger `dt = period · (missed + 1)`, capped
  at `MAX_STEP = 0.25` s. Never a burst of frames.
- **Release** (reasons `stop`, `guard`, `error`, `cancel`, `shutdown`): the lamp leaves its binding; with
  `restore` the driver's `stop()` is called (realtime off); every release except a takeover is reported.
- The lamp reports nothing back: `displayed` is always null; only an optical measurement knows.

Pinned by `session.json/clock` and `step_response.json` (`frames_after_step`).

### 6.1 Step response

Defined on the chain ALP source → ambient (baseline) → Device → clock, as in `step_response.json/setup`.
For a stage trace `(t, v)` (value at the end of each tick, t = 0 at the arrival of the step frame on a tick
boundary): `v0` = last value with `t ≤ 0`, `v1` = last value, `q = (v − v0)/(v1 − v0)`. `tNN` = first tick
with `q ≥ NN/100 − 1e-9`, and linearly interpolated between that tick and the previous one (previous = (0, 0)
before the first). Reference table (ms, interpolated, rising / falling, rgb8 stage):

| config | curve | tau | floor | rising t10/t50/t90 | falling t10/t50/t90 |
|---|---|---|---|---|---|
| A | 1.6 | 0.18 | 0.03 | 255/475/781 | 93/295/513 |
| B | codes | 0.18 | 0.03 | 155/397/702 | 128/379/647 |
| C | 1.6 | 0.10 | 0.03 | 205/405/594 | 67/239/438 |
| D | 1.6 | 0.13 | 0.03 | 224/432/658 | 78/262/466 |
| R | 1.4 | 0.10 | 0.04 | 184/388/583 | 74/258/457 |

The slew stage alone is 50/250/450 for every config (full swing at 2/s).

## 7. Driver capability model

A driver has a synchronous stream half (called from the clock, MUST NOT block) and an asynchronous session
half (called by the session manager):

| stream half | meaning |
|---|---|
| `start()` | enter realtime mode |
| `show(rgb8) → bool` | send one frame (flat RGB, bottom → top); false = not sent (e.g. send buffer full) |
| `stop()` | leave realtime mode |
| `warmup` | seconds after `start()` before frames are accepted |

| session half | meaning |
|---|---|
| `open()`, `close()` | connection or handshake (DTLS for Hue Entertainment goes here) |
| `prepare() → snapshot?` | take the lamp: capture its state, switch it on, bring it into the mode realtime needs |
| `restore(snapshot, base)` | best effort: reapply the captured state |
| `status() → {on, brightness, rgb, kelvin}?` | what the device reports (null = no answer) |
| `turn(on)`, `set_brightness(pct)`, `set_color(rgb)` | direct commands; unsupported → error |

Capabilities (`caps`):

| field | values | meaning |
|---|---|---|
| `kind` | `govee_lan`, `wled`, later `hue_entertainment` | driver id |
| `segments` | int | zones the engine samples |
| `max_rate_hz` | number | highest useful frame rate |
| `mode` | `stream` / `command` | many colours per frame vs. one colour, slow |
| `session` | `none` / `keepalive` / `handshake` | sessionless; falls back without frames; needs a handshake (`open()` at take, `close()` after release) |
| `keepalive_s` | number / null | device leaves realtime after this silence |
| `warmup_s` | number | as `warmup` |
| `restore` | `self` / `device_reports` / `none` / `unknown` | device returns by itself; state readable, engine reapplies; nothing; unmeasured |
| `exclusive` | bool | realtime fights other controllers or locks the device |
| `group` | string / null | exclusive group (devices sharing one session, e.g. one Hue entertainment area) |
| `discovery` | `multicast` / `mdns` / `static` | how devices are found |
| `status` | bool | can report on/off (guard, resume) |
| `commands` | list | supported direct commands |
| `preconditions` | list | e.g. `rgb_mode`, `entertainment_config`, `pairing` |
| `tested` | bool | profile verified on hardware |

Engine duties derived from the capabilities: repeat frames within `keepalive_s` (the clock's 1 s keepalive
covers Govee ~60 s and WLED ≥ 2 s), respect `warmup_s`, capture state before taking a lamp whose `restore`
is not `self`, keep one lamp in one session.

v0.1 drivers:

- **Govee LAN** (`govee_lan`): UDP 4003. razer `B1 01`/`B1 00` realtime on/off, stretched frame
  `BB 00 20 B0 01 N RGB·N` + XOR, base64 in `{"msg":{"cmd":"razer","data":{"pt":…}}}`. Commands `turn`,
  `brightness`, `colorwc`, `devStatus` (reply to port 4002 of the requester), `scan` (multicast
  239.255.255.250:4001). Profiles: H6076 7 segments, warm-up 1.0 s (tested); H607C 13 segments (documented,
  untested). `restore: unknown` (see §8.3). Frames dropped (not queued) when the send buffer is full; after a
  network error the next frame re-sends realtime-on first.
- **WLED** (`wled`): DDP (UDP 4048, 10-byte header, type 0x0B, push flag on the last packet, 480 LEDs per
  packet) or WLED UDP realtime DRGB/DNRGB (UDP 21324, byte 1 = timeout seconds). `restore: self` (WLED leaves
  realtime after the timeout), JSON API for on/off/brightness/status. Built from the published formats; not
  yet tested against a device.

## 8. Session lifecycle

### 8.1 States and transitions

```
idle ──start(effect, base)──▶ preparing ──prepare done + WARMUP──▶ streaming ──release(reason)──▶ idle
                                  │                                   ▲  │
                                  └──stop──▶ idle                     └──┘ start(other effect): takeover
```

- `start(ids, effect, base)`: strength `base` clamped to 5..100 % (device brightness = base/100). Lamps
  started together share one effect instance. Lamps already streaming are taken over immediately (no
  prepare, no restart). Cold lamps go to *preparing*: `prepare()` per lamp concurrently (a failure is logged
  and the lamp is started anyway), then `WARMUP = 1.0` s, then the clock binds them (driver `start()` +
  driver warm-up, Govee 1.0 s). A later start on the same lamp during preparing wins (start token).
- **Govee take** (formerly done by Home Assistant): `devStatus` snapshot → `turn on` → `colorwc` with the
  lamp's own RGB if it reported RGB mode, else `(255, 140, 60)` (razer is ignored in white-temperature mode)
  → `brightness 100`; commands 150 ms apart.
- `stop(id, restore = true)`: realtime off, then `restore(snapshot, base)` best effort.
  `restore = false`: neither (the caller takes the lamp over, e.g. direct on/off/colour command).
- Release by the clock: `guard` (lamp reported off) → no restore; `error`, `cancel` → restore;
  `shutdown` → restore, bounded to 3 s in total.

### 8.2 Guard and device failure

While streaming, lamps with `status` capability are polled every `STATUS_POLL = 5` s. A lamp that reports
`on = false` after `GRACE = 4.0` s since its start is released with reason `guard` (switched off by its
user). **No reply is not a release:** over UDP silence cannot be told apart from a lamp that is gone or a
status port held by another program (Home Assistant's Govee integration binds 4002). Missed polls are
counted and reported (`missed_polls`, `last_seen_s`). Send errors (`show` false) are counted; the lamp stays
bound and the next frame re-enters realtime. A lamp switched off at the wall without status polling is not
detected.

### 8.3 Restore — UNMEASURED

Whether a Govee lamp returns to its previous colour, white temperature, brightness or scene after
`B1 00` is **not measured** (measurement plan A–E in the phase-0 analysis is not executed). The engine
therefore captures `devStatus` before taking the lamp and reapplies it on release: off → `turn off`;
white temperature → `colorwc` with kelvin; else `colorwc` with the RGB; then `brightness`. Without a snapshot
(no reply) only the brightness goes back to `base`. All of this is best effort and may be visibly wrong
until the measurements exist. WLED restores itself.

### 8.4 Persistence and resume

On every start, stop, release and strength change the session writes
`{"version": 1, "devices": {id: {"effect", "base", "snapshot"}}}` atomically (temp file + rename). On
shutdown the file is left as it was. After a restart, every saved lamp whose driver reports `on = true`
(status retried for up to `resume_wait` s) is started again with its effect and strength; lamps reported
off or not answering are dropped (unless `resume_without_status`). The persisted snapshot (the state before
the very first take) is kept for the eventual restore. Live tuning overrides are not persisted. The ALP
receiver state is not persisted (idle until a sender is live again).

### 8.5 Timing constants

| constant | value | where |
|---|---|---|
| fps | 20 | clock |
| KEEPALIVE | 1.0 s | clock: repeat unchanged frames |
| MAX_STEP | 0.25 s | clock: largest dt after a stall |
| ALP TIMEOUT | 1.0 s | receiver |
| WARMUP | 1.0 s | session: take → realtime on |
| Govee warm-up | 1.0 s | driver: realtime on → frames |
| GRACE | 4.0 s | session guard |
| STATUS_POLL | 5.0 s | session guard |
| COMMAND_GAP | 0.15 s | Govee commands |
| restore at shutdown | ≤ 3.0 s | session |

# ALP v1: Ambient Light Protocol

A way for video apps to tell a light engine which colours are at the edges of the picture right now. ALP is only
the wire format; any app, any language and any receiver can speak it. The reference sender is the Android library
in `android/`.

The light engine does everything that comes after the colours: smoothing, interpolation, brightness, safety limits,
mapping onto lamps. A sender delivers edge colours that can be placed in time, nothing more.

The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

## Transport

UDP, one JSON object per datagram, UTF-8, default port **8131**. No handshake: a sender just starts sending, a
receiver can restart at any time.

- A sender MUST NOT send a datagram larger than **1200 bytes**, so it passes any path without fragmentation. With
  `[r,g,b]` triples this holds for about 60 fields in total over all edges; a sender with more fields reduces them.
- A receiver SHOULD accept datagrams up to **8192 bytes**, so senders with finer edges still work with it.

## Colour frame

```json
{"alp":1,"src":"com.example.player","seq":42,"t":918273,"hz":10,"pos":23308,
 "edges":{"l":[[12,40,200],[…]],"r":[[…]],"t":[[…]],"b":[[…]]}}
```

| Field | Required | Meaning |
|---|---|---|
| `alp` | yes | Protocol version, `1`. A receiver discards unknown versions. |
| `src` | yes | Id of the sender, freely chosen and stable (e.g. a package name). Several senders at once are allowed; which one wins is the engine's decision. |
| `seq` | yes | Counts up per sender. A datagram with a smaller `seq` than the last one is stale (UDP does not order). When a sender starts anew (restart) `seq` starts small again; after a stop or a timeout any `seq` is accepted. |
| `t` | yes for senders | The sender's monotonic clock in ms, for measuring intervals and jitter. Unrelated to the receiver's clock. A receiver MAY ignore it, and MUST NOT reject a datagram that lacks it. |
| `hz` | yes | Nominal frames per second, so the engine knows how far it has to interpolate. |
| `pos` | no | Media position in ms the colours belong to. Absent for sources without a position (live, screen). |
| `edges` | yes | Per edge a list of `[r,g,b]`, sRGB 0..255. Edges: `l` left, `r` right, `t` top, `b` bottom. Edges the sender does not measure are absent. |

Order of the fields, as seen by someone in front of the screen:

- `l` and `r` run **bottom to top**.
- `t` and `b` run **left to right**.

The number of fields per edge is free. An engine scales to its lamps; zones are normalised and are not LEDs. Each
field is the mean of a strip along the border of the actual picture. Letterbox and pillarbox bars are not counted
by the sender.

HDR: a sender converts HDR video to sRGB before sending (the Android library decodes PQ and HLG, with 203 nits as
white). ALP carries sRGB only.

## Stop

```json
{"alp":1,"src":"com.example.player","seq":43,"t":918300,"stop":true}
```

Sent once as soon as the picture no longer runs: pause, buffering, end, error, seek, leaving, ambient light off.
After it no frames of that sender follow until the picture runs again. `t` is required here as in a frame.

## Timeout

Datagrams get lost, the stop too. When nothing arrives from a sender for **1000 ms**, the receiver treats it as
stopped. An active sender therefore keeps sending at `hz` while the picture stands still, and `hz` is at least 2.

## What ALP does not have

No lamps, no lamp IPs, no brightness and no effects. No return channel: the sender does not learn whether anyone
listens, and playback never depends on it.

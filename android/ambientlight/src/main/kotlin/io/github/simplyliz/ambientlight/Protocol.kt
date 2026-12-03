package io.github.simplyliz.ambientlight

/**
 * ALP, the Ambient Light Protocol, version 1 (docs/spec/alp-v1.md): one JSON object per UDP datagram, UTF-8.
 *
 *     {"alp":1,"src":"…","seq":42,"t":918273,"hz":10,"pos":23308,"edges":{"l":[[r,g,b],…],"r":[…]}}
 *     {"alp":1,"src":"…","seq":43,"t":918300,"stop":true}
 *
 * Only what a light engine needs to place the colours in time and space; nothing about the app, the player or a lamp.
 */
object Protocol {
    const val VERSION = 1
    const val PORT = 8131

    /** Without a datagram for this long a receiver treats the source as stopped (a lost stop, a dead sender). */
    const val TIMEOUT_MS = 1_000L

    /** [positionMs]: the media position the colours belong to, or null when the source has none (live, screen). */
    fun frame(source: String, seq: Int, timeMs: Long, hz: Int, positionMs: Long?, e: Edges): String = buildString(400) {
        head(source, seq, timeMs)
        append(",\"hz\":").append(hz)
        if (positionMs != null) append(",\"pos\":").append(positionMs)
        append(",\"edges\":{")
        var first = true
        for ((key, fields) in arrayOf("l" to e.left, "r" to e.right, "t" to e.top, "b" to e.bottom)) {
            if (fields.isEmpty()) continue
            if (!first) append(',')
            first = false
            append('"').append(key).append("\":")
            fields(fields)
        }
        append("}}")
    }

    fun stop(source: String, seq: Int, timeMs: Long): String = buildString(80) {
        head(source, seq, timeMs)
        append(",\"stop\":true}")
    }

    private fun StringBuilder.head(source: String, seq: Int, timeMs: Long) {
        append("{\"alp\":").append(VERSION)
        append(",\"src\":\"")
        // a source id is the sender's own choice; keep it a plain JSON string
        for (c in source) when {
            c == '"' || c == '\\' -> append('\\').append(c)
            c < ' ' -> append(' ')
            else -> append(c)
        }
        append("\",\"seq\":").append(seq)
        append(",\"t\":").append(timeMs)
    }

    private fun StringBuilder.fields(f: Array<IntArray>) {
        append('[')
        f.forEachIndexed { i, c ->
            if (i > 0) append(',')
            append('[').append(c[0]).append(',').append(c[1]).append(',').append(c[2]).append(']')
        }
        append(']')
    }
}

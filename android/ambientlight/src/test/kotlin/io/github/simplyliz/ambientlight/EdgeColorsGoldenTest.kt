package io.github.simplyliz.ambientlight

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Pins algorithm A (the sRGB mean, production until 2.12.2026, still EdgeColors' own default) bit for bit on deterministic synthetic frames. The expected strings
 * were recorded from the code before the field reduction became pluggable (tag ambilight-aq1-baseline); any change
 * to A, the bar detection or the field geometry fails here.
 */
class EdgeColorsGoldenTest {
    private fun rgb(r: Int, g: Int, b: Int) = (0xff shl 24) or (r shl 16) or (g shl 8) or b

    /** Deterministic noise: a 32-bit LCG, no java.util.Random so the frames never depend on the JDK. */
    private class Lcg(private var s: Int) { fun next(): Int { s = s * 1664525 + 1013904223; return s ushr 24 } }

    private fun noise(w: Int, h: Int, seed: Int): IntArray {
        val r = Lcg(seed)
        return IntArray(w * h) { rgb(r.next(), r.next(), r.next()) }
    }

    private fun dump(e: Edges): String {
        fun side(a: Array<IntArray>) = a.joinToString(" ") { it.joinToString(",") }
        return "bars ${e.bars.top},${e.bars.bottom},${e.bars.left},${e.bars.right} | l ${side(e.left)} | r ${side(e.right)} | t ${side(e.top)} | b ${side(e.bottom)}"
    }

    @Test fun `noise 64x36, default layout`() {
        val e = EdgeColors().compute(noise(64, 36, 1), 64, 36, 0)
        assertEquals(G1, dump(e))
    }

    @Test fun `gradients 128x72, all four edges`() {
        val w = 128; val h = 72
        val f = IntArray(w * h) { val x = it % w; val y = it / w; rgb(x * 2, y * 3, (x * y) % 256) }
        val e = EdgeColors(Layout(left = 5, right = 5, top = 3, bottom = 3, depth = 0.2f)).compute(f, w, h, 0)
        assertEquals(G2, dump(e))
    }

    @Test fun `letterboxed noise 256x144 once the bars count`() {
        val w = 256; val h = 144
        val pic = noise(w, h, 7)
        val f = IntArray(w * h) { val y = it / w; if (y < 18 || y >= h - 18) rgb(5, 5, 5) else pic[it] }
        val c = EdgeColors(Layout(left = 7, right = 7, top = 4, bottom = 4))
        c.compute(f, w, h, 0); c.compute(f, w, h, 1_000)
        assertEquals(G3, dump(c.compute(f, w, h, 2_500)))
    }

    @Test fun `pillarboxed noise 64x36, deepest strip`() {
        val w = 64; val h = 36
        val pic = noise(w, h, 3)
        val f = IntArray(w * h) { val x = it % w; if (x < 8 || x >= w - 8) rgb(0, 0, 0) else pic[it] }
        val c = EdgeColors(Layout(left = 3, right = 9, top = 0, bottom = 2, depth = 0.5f))
        c.compute(f, w, h, 0)
        assertEquals(G4, dump(c.compute(f, w, h, 2_000)))
    }

    companion object {
        const val G1 =
            "bars 0,0,0,0 | l 119,141,127 136,149,135 146,137,127 103,131,135 129,141,126 116,107,127 119,115,112 | r 126,134,127 121,130,126 111,149,117 122,120,141 130,127,127 130,116,126 127,136,131 | t  | b "
        const val G2 =
            "bars 0,0,0,0 | l 25,194,121 25,152,120 25,108,119 25,65,115 25,21,75 | r 229,194,126 229,152,129 229,108,126 229,65,128 229,21,129 | t 41,20,87 126,20,117 212,20,123 | b 41,194,122 126,194,125 212,194,126"
        const val G3 =
            "bars 18,18,0,0 | l 128,129,129 133,122,133 126,130,127 125,124,132 126,130,124 126,127,126 125,131,125 | r 131,126,128 127,126,119 127,129,127 127,124,126 132,124,125 129,122,128 123,129,131 | t 125,129,124 130,127,124 130,127,124 125,130,130 | b 129,128,131 130,130,131 128,129,127 128,125,127"
        const val G4 =
            "bars 0,0,8,8 | l 123,124,122 128,128,118 119,120,123 | r 130,133,128 129,135,131 131,124,125 133,124,140 112,143,126 124,127,127 139,119,129 134,130,122 123,139,118 | t  | b 127,127,120 128,130,131"
    }
}

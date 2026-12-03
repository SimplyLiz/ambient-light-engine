package io.github.simplyliz.ambientlight

import io.github.simplyliz.ambientlight.field.Color
import io.github.simplyliz.ambientlight.field.Dominant
import io.github.simplyliz.ambientlight.field.EdgeWeighted
import io.github.simplyliz.ambientlight.field.Hybrid
import io.github.simplyliz.ambientlight.field.LinearMean
import io.github.simplyliz.ambientlight.field.LumaChroma
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.sqrt

/** The reducers A–F on single patches. */
class FieldReducersTest {
    private val w = 20
    private val h = 20
    private fun rgb(r: Int, g: Int, b: Int) = (0xff shl 24) or (r shl 16) or (g shl 8) or b
    private fun patch(color: (x: Int, y: Int) -> Int) = IntArray(w * h) { color(it % w, it / w) }
    private fun reduce(f: FieldReducer, p: IntArray, side: Side = Side.LEFT) = IntArray(3).also { f.reduce(p, w, 0, w, 0, h, side, it) }
    private fun all() = listOf("A" to FieldReducer.SRGB_MEAN, "B" to LinearMean(), "C" to EdgeWeighted(), "D" to Dominant(), "E" to Hybrid(), "F" to LumaChroma())
    private fun lum(c: IntArray) = Color.luminance(Color.DECODE[c[0]], Color.DECODE[c[1]], Color.DECODE[c[2]])
    private fun lab(c: IntArray) = FloatArray(3).also { Color.oklab8(c[0], c[1], c[2], it) }

    @Test fun `a uniform patch gives its colour, every algorithm`() {
        val colors = listOf(intArrayOf(0, 0, 0), intArrayOf(255, 255, 255), intArrayOf(255, 0, 0), intArrayOf(0, 255, 0), intArrayOf(0, 0, 255),
            intArrayOf(3, 200, 90), intArrayOf(12, 12, 12), intArrayOf(230, 180, 150), intArrayOf(255, 0, 255), intArrayOf(40, 10, 70))
        for ((name, f) in all()) for (c in colors) {
            val out = reduce(f, patch { _, _ -> rgb(c[0], c[1], c[2]) })
            for (k in 0..2) assertEquals("$name ${c.toList()} → ${out.toList()}", c[k].toDouble(), out[k].toDouble(), 1.0)
        }
    }

    @Test fun `half black half white - A averages codes, B light`() {
        val p = patch { x, _ -> if (x < w / 2) rgb(0, 0, 0) else rgb(255, 255, 255) }
        assertArrayEquals(intArrayOf(128, 128, 128), reduce(FieldReducer.SRGB_MEAN, p))
        assertArrayEquals(intArrayOf(188, 188, 188), reduce(LinearMean(), p)) // linear 0.5 is sRGB 188
    }

    @Test fun `C weighs the screen edge more, on every side`() {
        val blueOut = intArrayOf(0, 0, 255)
        for (side in Side.entries) {
            // blue in the outer quarter of the patch, red elsewhere
            val p = patch { x, y ->
                val outer = when (side) { Side.LEFT -> x < w / 4; Side.RIGHT -> x >= w - w / 4; Side.TOP -> y < h / 4; Side.BOTTOM -> y >= h - h / 4 }
                if (outer) rgb(0, 0, 255) else rgb(255, 0, 0)
            }
            val b = reduce(LinearMean(), p, side); val c = reduce(EdgeWeighted(), p, side)
            assertTrue("$side B ${b.toList()} C ${c.toList()}", c[2] > b[2] && c[0] < b[0])
            assertTrue(blueOut[2] >= c[2])
        }
    }

    @Test fun `D - a small bright detail on dark red stays dark red`() {
        // 3 % white pixels (12 of 400) scattered on dark red
        val p = patch { x, y -> if ((x * 7 + y * 13) % 33 == 0) rgb(255, 255, 255) else rgb(90, 0, 0) }
        val n = p.count { it == rgb(255, 255, 255) }
        assertTrue("$n white", n in 10..14)
        val d = reduce(Dominant(), p)
        assertArrayEquals(intArrayOf(90, 0, 0), d)
        assertTrue(lum(d) <= lum(reduce(LinearMean(), p)))
    }

    @Test fun `D - a bright winner is held to the patch's mean luminance`() {
        // white is the largest single bin (40 %) but most of the patch is dark: white wins, but may not light the room
        val p = patch { x, _ -> when { x < 8 -> rgb(255, 255, 255); x < 14 -> rgb(90, 0, 0); else -> rgb(0, 0, 90) } }
        val d = reduce(Dominant(), p)
        val mean = reduce(LinearMean(), p)
        assertTrue("D ${d.toList()} mean ${mean.toList()}", lum(d) <= lum(mean) * 1.02f)
        assertTrue("not white: ${d.toList()}", d.all { it < 200 })
        // and still the winner's chromaticity: grey
        assertTrue(abs(d[0] - d[1]) <= 1 && abs(d[1] - d[2]) <= 1)
    }

    @Test fun `E - one clear colour gives D, a scattered patch gives B`() {
        val clear = patch { x, y -> if (x == 0 && y < 4) rgb(255, 255, 0) else rgb(20, 120, 200) }
        assertArrayEquals(reduce(Dominant(), clear), reduce(Hybrid(), clear))
        // every pixel in its own histogram bin: the winner has 1/400, confidence 0
        val scattered = patch { x, y -> val i = y * w + x; rgb((i * 37) % 256, (i * 101) % 256, (i * 59) % 256) }
        assertArrayEquals(reduce(LinearMean(), scattered), reduce(Hybrid(), scattered))
    }

    @Test fun `F - white pixels do not shift the hue, luminance as B, no saturation above the pixels'`() {
        val red = intArrayOf(200, 30, 30)
        val p = patch { x, y -> if ((x + y) % 10 < 3) rgb(255, 255, 255) else rgb(red[0], red[1], red[2]) }
        val f = reduce(LumaChroma(), p)
        val lf = lab(f); val lr = lab(red)
        val hue = { l: FloatArray -> Math.toDegrees(atan2(l[2], l[1]).toDouble()) }
        assertEquals("hue of ${f.toList()}", hue(lr), hue(lf), 2.0)
        assertEquals(lum(reduce(LinearMean(), p)).toDouble(), lum(f).toDouble(), 0.01)
        val sat = { l: FloatArray -> sqrt(l[1] * l[1] + l[2] * l[2]) / l[0] }
        assertTrue("F sat ${sat(lf)} red sat ${sat(lr)}", sat(lf) <= sat(lr) + 1e-3f)
    }

    @Test fun `encode is the exact inverse of decode`() {
        for (i in 0..255) assertEquals(i, Color.encode(Color.DECODE[i]))
        assertEquals(0, Color.encode(-1f)); assertEquals(255, Color.encode(2f))
    }

    @Test fun `reducers keep the field geometry - EdgeColors with B on a uniform frame`() {
        val e = EdgeColors(reducer = LinearMean()).compute(IntArray(64 * 36) { rgb(10, 100, 200) }, 64, 36, 0)
        e.left.forEach { assertArrayEquals(intArrayOf(10, 100, 200), it) }
        e.right.forEach { assertArrayEquals(intArrayOf(10, 100, 200), it) }
    }
}

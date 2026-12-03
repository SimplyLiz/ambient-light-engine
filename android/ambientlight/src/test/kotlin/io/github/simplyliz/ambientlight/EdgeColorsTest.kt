package io.github.simplyliz.ambientlight

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test

/** Frames as PixelCopy gives them: 0xAARRGGBB, rows from the top down. */
class EdgeColorsTest {
    private val w = 64
    private val h = 36

    private fun frame(color: (x: Int, y: Int) -> Int) = IntArray(w * h) { color(it % w, it / w) }
    private fun rgb(r: Int, g: Int, b: Int) = (0xff shl 24) or (r shl 16) or (g shl 8) or b
    private val black = rgb(0, 0, 0)

    @Test fun `left is the left edge, right the right, field 0 the bottom, field 6 the top`() {
        // left half red, right half blue; the top field (rows 0..5) green, the bottom field (rows 31..35) white
        val f = frame { x, y ->
            when {
                y < 6 -> rgb(0, 200, 0)
                y >= 31 -> rgb(255, 255, 255)
                x < w / 2 -> rgb(200, 0, 0)
                else -> rgb(0, 0, 200)
            }
        }
        val e = EdgeColors().compute(f, w, h, 0)
        assertArrayEquals(intArrayOf(255, 255, 255), e.left[0])
        assertArrayEquals(intArrayOf(255, 255, 255), e.right[0])
        assertArrayEquals(intArrayOf(0, 200, 0), e.left[6])
        assertArrayEquals(intArrayOf(0, 200, 0), e.right[6])
        assertArrayEquals(intArrayOf(200, 0, 0), e.left[3])
        assertArrayEquals(intArrayOf(0, 0, 200), e.right[3])
    }

    @Test fun `seven fields cover the height, each the rounded mean of its strip`() {
        // a vertical gradient: each field's mean follows the rows it covers
        val f = frame { _, y -> rgb(y * 7, 0, 0) }
        val e = EdgeColors().compute(f, w, h, 0)
        assertEquals(7, e.left.size)
        // bottom field: rows 31..35 (36 rows / 7 → 5 or 6 rows each), mean 33 * 7 = 231
        assertEquals(231, e.left[0][0])
        assertEquals(e.left.map { it[0] }.sortedDescending(), e.left.map { it[0] })
    }

    @Test fun `the strip is 15 percent of the width, the middle does not count`() {
        val strip = Math.round(w * Layout().depth)
        val f = frame { x, _ -> if (x < strip || x >= w - strip) rgb(10, 20, 30) else rgb(250, 250, 250) }
        val e = EdgeColors().compute(f, w, h, 0)
        e.left.forEach { assertArrayEquals(intArrayOf(10, 20, 30), it) }
        e.right.forEach { assertArrayEquals(intArrayOf(10, 20, 30), it) }
    }

    /** 2.39:1 in 16:9: 5 black rows top and bottom around a picture that is blue at the top, red at the bottom. */
    private val letterbox = frame { _, y ->
        when {
            y < 5 || y >= h - 5 -> rgb(8, 8, 8)
            y < h / 2 -> rgb(0, 0, 220)
            else -> rgb(220, 0, 0)
        }
    }

    @Test fun `letterbox bars count only after two seconds of black`() {
        val c = EdgeColors()
        val first = c.compute(letterbox, w, h, 0)
        assertEquals(0, first.bars.top); assertEquals(0, first.bars.bottom)
        // the bars are in the outer fields: darker than the picture next to them
        assertEquals(true, first.left[0][0] < 220)
        val before = c.compute(letterbox, w, h, 1_999)
        assertEquals(0, before.bars.top)
        val after = c.compute(letterbox, w, h, 2_000)
        assertEquals(5, after.bars.top); assertEquals(5, after.bars.bottom)
        assertArrayEquals(intArrayOf(220, 0, 0), after.left[0])
        assertArrayEquals(intArrayOf(0, 0, 220), after.right[6])
    }

    @Test fun `a bar ends as soon as its rows light up`() {
        val c = EdgeColors()
        c.compute(letterbox, w, h, 0)
        assertEquals(5, c.compute(letterbox, w, h, 3_000).bars.top)
        val full = frame { _, _ -> rgb(100, 100, 100) }
        assertEquals(0, c.compute(full, w, h, 3_100).bars.top)
        // and needs its two seconds again
        assertEquals(0, c.compute(letterbox, w, h, 3_200).bars.top)
        assertEquals(5, c.compute(letterbox, w, h, 5_200).bars.top)
    }

    @Test fun `a black frame is a fade, not a letterbox - at most a third per side`() {
        val c = EdgeColors()
        val dark = frame { _, _ -> black }
        c.compute(dark, w, h, 0)
        val e = c.compute(dark, w, h, 5_000)
        assertEquals(h / 3, e.bars.top); assertEquals(h / 3, e.bars.bottom)
        e.left.forEach { assertArrayEquals(intArrayOf(0, 0, 0), it) }
    }

    @Test fun `pillarbox columns are left out like letterbox rows`() {
        // 4:3 inside 16:9: 8 black columns each side, green picture
        val f = frame { x, _ -> if (x < 8 || x >= w - 8) black else rgb(0, 180, 0) }
        val c = EdgeColors()
        c.compute(f, w, h, 0)
        val e = c.compute(f, w, h, 2_500)
        assertEquals(8, e.bars.left); assertEquals(8, e.bars.right)
        e.left.forEach { assertArrayEquals(intArrayOf(0, 180, 0), it) }
        e.right.forEach { assertArrayEquals(intArrayOf(0, 180, 0), it) }
    }

    @Test fun `noise just above black is not a bar`() {
        val f = frame { _, y -> if (y < 5) rgb(30, 30, 30) else rgb(120, 120, 120) }
        val c = EdgeColors()
        c.compute(f, w, h, 0)
        assertEquals(0, c.compute(f, w, h, 3_000).bars.top)
    }

    @Test fun `SDR passes untouched, PQ reference white is sRGB white, PQ black stays black`() {
        val px = intArrayOf(rgb(12, 34, 56))
        Transfer.SDR.toSrgb(px)
        assertEquals(rgb(12, 34, 56), px[0])
        // 203 nits in PQ is code 0.5807 → 148 of 255; grey, so the BT.2020 → BT.709 matrix leaves it grey
        val pq = intArrayOf(rgb(148, 148, 148), rgb(0, 0, 0), rgb(255, 255, 255))
        Transfer.PQ.toSrgb(pq)
        val white = pq[0]
        listOf(white shr 16 and 0xff, white shr 8 and 0xff, white and 0xff).forEach { assertEquals(255.0, it.toDouble(), 2.0) }
        assertEquals(rgb(0, 0, 0), pq[1])
        assertEquals(rgb(255, 255, 255), pq[2])
    }

    @Test fun `the measured HDR10 purple decodes close to its SDR twin`() {
        // PixelCopy on the Bravia: HDR10 clip 118,100,143, the same scene in SDR 160,106,248
        val px = intArrayOf(rgb(118, 100, 143))
        Transfer.PQ.toSrgb(px)
        assertEquals(160.0, (px[0] shr 16 and 0xff).toDouble(), 10.0)
        assertEquals(106.0, (px[0] shr 8 and 0xff).toDouble(), 10.0)
        assertEquals(248.0, (px[0] and 0xff).toDouble(), 10.0)
    }

    @Test fun `top and bottom fields run left to right`() {
        val f = frame { x, y -> if (y < h / 2) (if (x < w / 2) rgb(255, 0, 0) else rgb(0, 0, 255)) else (if (x < w / 2) rgb(0, 255, 0) else rgb(255, 255, 0)) }
        val e = EdgeColors(Layout(left = 0, right = 0, top = 2, bottom = 2)).compute(f, w, h, 0)
        assertEquals(0, e.left.size)
        assertArrayEquals(intArrayOf(255, 0, 0), e.top[0]); assertArrayEquals(intArrayOf(0, 0, 255), e.top[1])
        assertArrayEquals(intArrayOf(0, 255, 0), e.bottom[0]); assertArrayEquals(intArrayOf(255, 255, 0), e.bottom[1])
    }

    @Test fun `ALP frame carries source, order, time, rate, position and only the edges sent`() {
        val e = Edges(Array(7) { intArrayOf(it, 0, 0) }, Array(7) { intArrayOf(0, 0, it) }, emptyArray(), emptyArray(), Bars(0, 0, 0, 0))
        assertEquals(
            """{"alp":1,"src":"tv","seq":5,"t":900,"hz":10,"pos":61000,"edges":{"l":[[0,0,0],[1,0,0],[2,0,0],[3,0,0],[4,0,0],[5,0,0],[6,0,0]],"r":[[0,0,0],[0,0,1],[0,0,2],[0,0,3],[0,0,4],[0,0,5],[0,0,6]]}}""",
            Protocol.frame("tv", 5, 900, 10, 61_000, e),
        )
        assertEquals("""{"alp":1,"src":"tv","seq":5,"t":900,"hz":10,"edges":{"l":[[0,0,0],[1,0,0],[2,0,0],[3,0,0],[4,0,0],[5,0,0],[6,0,0]],"r":[[0,0,0],[0,0,1],[0,0,2],[0,0,3],[0,0,4],[0,0,5],[0,0,6]]}}""",
            Protocol.frame("tv", 5, 900, 10, null, e))
    }

    @Test fun `ALP stop, and a source id stays a valid JSON string`() {
        assertEquals("""{"alp":1,"src":"a\"b\\c d","seq":6,"t":1000,"stop":true}""", Protocol.stop("a\"b\\c\nd", 6, 1000))
    }
}

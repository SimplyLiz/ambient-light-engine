package io.github.simplyliz.ambientlight

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.random.Random

class ColorCorrectionTest {
    private fun mul(m: DoubleArray, v: DoubleArray) = DoubleArray(3) { r -> m[r * 3] * v[0] + m[r * 3 + 1] * v[1] + m[r * 3 + 2] * v[2] }

    /** What the Bravia's copy does: the video's R'G'B' encoded with [video], decoded with BT.601. */
    private fun pixelCopy(rgb: DoubleArray, video: YCbCrMatrix) = mul(YCbCrMatrix.BT601.decode(), mul(video.encode(), rgb))

    private fun corrected(m: FloatArray, rgb: DoubleArray): FloatArray =
        FloatArray(3) { rgb[it].toFloat() }.also { ColorCorrection.apply(m, it, 0) }

    @Test fun encodeThenDecodeIsIdentity() {
        for (k in YCbCrMatrix.entries) {
            val id = ColorCorrection.multiply(k.decode(), k.encode())
            for (i in 0 until 9) assertEquals("$k [$i]", if (i % 4 == 0) 1.0 else 0.0, id[i], 1e-12)
        }
    }

    @Test fun undoesTheWrongDecodeForRandomColours() {
        val rnd = Random(4711)
        for (video in listOf(YCbCrMatrix.BT709, YCbCrMatrix.BT2020)) {
            val m = ColorCorrection.matrix(YCbCrMatrix.BT601, video, ColorRange.LIMITED)!!
            repeat(1000) {
                val rgb = DoubleArray(3) { rnd.nextDouble() }
                val back = corrected(m, pixelCopy(rgb, video))
                for (c in 0..2) assertEquals("$video $c", rgb[c], back[c].toDouble(), 2e-6)
            }
        }
    }

    @Test fun greysStayUnchanged() {
        for (video in listOf(YCbCrMatrix.BT709, YCbCrMatrix.BT2020)) {
            val m = ColorCorrection.matrix(YCbCrMatrix.BT601, video, ColorRange.UNKNOWN)!!
            for (g in listOf(0.0, 0.0627, 0.5, 0.92, 1.0, 1.3, -0.05)) {
                val out = corrected(m, doubleArrayOf(g, g, g))
                for (c in 0..2) assertEquals(g, out[c].toDouble(), 1e-6)
            }
        }
    }

    @Test fun limitedRangeOffsetsCancel() {
        // encoder: limited-range Y'CbCr (16 + 219·Y, 128 + 224·C in 8-bit units); copy: expands it back, decodes with 601
        val video = YCbCrMatrix.BT2020
        val m = ColorCorrection.matrix(YCbCrMatrix.BT601, video, ColorRange.LIMITED)!!
        val rgb = doubleArrayOf(0.8, 0.3, 0.1)
        val ycc = mul(video.encode(), rgb)
        val coded = doubleArrayOf(16 + 219 * ycc[0], 128 + 224 * ycc[1], 128 + 224 * ycc[2])
        val expanded = doubleArrayOf((coded[0] - 16) / 219, (coded[1] - 128) / 224, (coded[2] - 128) / 224)
        val back = corrected(m, mul(YCbCrMatrix.BT601.decode(), expanded))
        for (c in 0..2) assertEquals(rgb[c], back[c].toDouble(), 2e-6)
    }

    @Test fun noCorrectionWhereNothingIsProven() {
        assertNull("601 video on a 601 decoder: identity", ColorCorrection.matrix(YCbCrMatrix.BT601, YCbCrMatrix.BT601, ColorRange.LIMITED))
        assertNull("unset matrix", ColorCorrection.matrix(YCbCrMatrix.BT601, null, ColorRange.LIMITED))
        assertNull("unknown decoder", ColorCorrection.matrix(null, YCbCrMatrix.BT709, ColorRange.LIMITED))
        assertNull("full range unmeasured", ColorCorrection.matrix(YCbCrMatrix.BT601, YCbCrMatrix.BT709, ColorRange.FULL))
    }

    @Test fun decoderKnownOnMeasuredDeviceAndBitmaps() {
        assertEquals(YCbCrMatrix.BT601, ColorCorrection.captureDecodes("mt5895", "argb8888"))
        assertEquals(YCbCrMatrix.BT601, ColorCorrection.captureDecodes("mt5895", "f16-ext"))
        assertNull(ColorCorrection.captureDecodes("mt5895", "f16-linear"))
        assertNull(ColorCorrection.captureDecodes("qcom", "argb8888"))
        assertNull(ColorCorrection.captureDecodes(null, "argb8888"))
    }

    @Test fun correctionOnlyOnF16Ext() {
        assertEquals(YCbCrMatrix.BT601, ColorCorrection.correctionDecoder("mt5895", "f16-ext"))
        assertNull("8-bit copy clipped already: no correction", ColorCorrection.correctionDecoder("mt5895", "argb8888"))
        assertNull(ColorCorrection.correctionDecoder("mt5895", "f16-linear"))
        assertNull(ColorCorrection.correctionDecoder("qcom", "f16-ext"))
        assertNull(ColorCorrection.correctionDecoder(null, "f16-ext"))
    }

    @Test fun matrixFor709MatchesTheFit() {
        // the fit's finding in numbers: decode-601 makes green too high and red/blue too low; the correction reverses it
        val m = ColorCorrection.matrix(YCbCrMatrix.BT601, YCbCrMatrix.BT709, ColorRange.LIMITED)!!
        val green = corrected(m, pixelCopy(doubleArrayOf(0.0, 1.0, 0.0), YCbCrMatrix.BT709))
        assertArrayEquals(floatArrayOf(0f, 1f, 0f), green, 1e-5f)
        val seen = pixelCopy(doubleArrayOf(0.0, 1.0, 0.0), YCbCrMatrix.BT709)
        assertTrue("PixelCopy shows pure 709 green too high: ${seen.toList()}", seen[1] > 1.1)
    }

    @Test fun halfFloats() {
        assertEquals(1f, Half.toFloat(0x3c00), 0f)
        assertEquals(-1f, Half.toFloat(0xbc00), 0f)
        assertEquals(-2f, Half.toFloat(0xc000.toShort().toInt()), 0f) // sign-extended short
        assertEquals(65504f, Half.toFloat(0x7bff), 0f)
        assertEquals(5.9604645E-8f, Half.toFloat(0x0001), 0f)
        assertEquals(-0f, Half.toFloat(0x8000), 0f)
        assertEquals(0.33325195f, Half.toFloat(0x3555), 0f)
        assertEquals(1.5f, Half.toFloat(0x3e00), 0f)
        assertTrue(Half.toFloat(0x7c00).isInfinite())
    }

    @Test fun floatPathWithoutMatrixMatchesTheEightBitPath() {
        for (t in Transfer.entries) {
            val ints = IntArray(256) { v -> (0xff shl 24) or (v shl 16) or ((255 - v) shl 8) or (v * 7 and 0xff) }
            val floats = FloatArray(256 * 3)
            ints.forEachIndexed { i, p -> floats[3 * i] = (p shr 16 and 0xff) / 255f; floats[3 * i + 1] = (p shr 8 and 0xff) / 255f; floats[3 * i + 2] = (p and 0xff) / 255f }
            val viaFloat = IntArray(256)
            t.toSrgb(floats, 256, null, viaFloat)
            val viaInt = ints.copyOf().also(t::toSrgb)
            var worst = 0
            for (i in 0 until 256) for (s in intArrayOf(16, 8, 0)) worst = maxOf(worst, abs((viaFloat[i] shr s and 0xff) - (viaInt[i] shr s and 0xff)))
            assertTrue("$t differs by $worst codes", worst <= 1)
            if (t == Transfer.SDR) assertEquals(0, worst)
        }
    }

    @Test fun tableAgreesWithFormula() {
        for (t in listOf(Transfer.PQ, Transfer.HLG)) for (i in 0..10_000) {
            val c = i / 10_000f
            val exact = t.light(c, exact = true); val lut = t.light(c)
            assertTrue("$t at $c: $lut vs $exact", abs(lut - exact) <= 1e-3f * maxOf(exact, 0.01f))
        }
    }

    @Test fun hdrKeepsNegativesUntilTheEnd() {
        // a saturated BT.2020 red at reference white: the 2020→709 matrix pushes green and blue below 0, the curve clips
        val code = Transfer.PQ.let { pq -> (0..1000).map { it / 1000f }.minBy { abs(pq.light(it) - 1f) } }
        val px = floatArrayOf(code, 0f, 0f)
        val out = IntArray(1)
        Transfer.PQ.toSrgb(px, 1, null, out)
        assertEquals(255, out[0] shr 16 and 0xff)
        assertEquals(0, out[0] shr 8 and 0xff)
    }
}

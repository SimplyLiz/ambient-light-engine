package io.github.simplyliz.ambientlight

import kotlin.math.exp
import kotlin.math.pow

/**
 * The video's transfer curve, for bringing PixelCopy's pixels to sRGB. SDR comes as it is shown. HDR does not, at
 * least on MediaTek TVs (Sony Bravia, MT5895): the copy holds the buffer's code values unconverted, BT.2020 primaries
 * with PQ or HLG, as if they were sRGB. Measured there: an HDR10 test clip read 118,100,143, decoded as below 165,97,244;
 * the same scene in SDR 160,106,248.
 *
 * HDR is decoded to light, [REFERENCE_WHITE] nits become sRGB white (brighter clips; brightness is the light
 * engine's business), BT.2020 goes to BT.709 by matrix, then the sRGB curve.
 */
enum class Transfer {
    SDR, PQ, HLG;

    /** Converts [argb] in place. */
    fun toSrgb(argb: IntArray) {
        if (this == SDR) return
        val light = if (this == PQ) PQ_LIGHT else HLG_LIGHT
        for (i in argb.indices) {
            val p = argb[i]
            val r = light[p shr 16 and 0xff]; val g = light[p shr 8 and 0xff]; val b = light[p and 0xff]
            val r7 = 1.6605f * r - 0.5876f * g - 0.0728f * b
            val g7 = -0.1246f * r + 1.1329f * g - 0.0083f * b
            val b7 = -0.0182f * r - 0.1006f * g + 1.1187f * b
            argb[i] = (p and 0xff000000.toInt()) or (oetf(r7) shl 16) or (oetf(g7) shl 8) or oetf(b7)
        }
    }

    /**
     * The float path (E1b): [rgb] holds [n] pixels as r, g, b code values, 0..1
     * nominal; an F16 copy's negatives and values above 1 are kept. [matrix]: the capture's YCbCr correction
     * ([ColorCorrection.matrix]) or null. Writes opaque sRGB 0..255 into [argb]; [rgb] is overwritten.
     *
     * Order: the correction on the non-linear code values, then for SDR clip to 0..1 and round to 8 bit (the codes are
     * sent as they are, like the 8-bit path). For HDR the code is clipped to 0..1 (PQ and HLG are only defined there),
     * decoded to light ([exact]: by formula, else a 4096-step table with linear interpolation), BT.2020 → BT.709 with
     * negatives kept, and only the sRGB curve clips (0..1). Alpha is ignored (the copies are opaque).
     */
    fun toSrgb(rgb: FloatArray, n: Int, matrix: FloatArray?, argb: IntArray, exact: Boolean = false) {
        var i = 0
        for (p in 0 until n) {
            if (matrix != null) ColorCorrection.apply(matrix, rgb, i)
            val r = rgb[i]; val g = rgb[i + 1]; val b = rgb[i + 2]
            argb[p] = if (this == SDR) {
                OPAQUE or (code8(r) shl 16) or (code8(g) shl 8) or code8(b)
            } else {
                val lr = light(r, exact); val lg = light(g, exact); val lb = light(b, exact)
                val r7 = 1.6605f * lr - 0.5876f * lg - 0.0728f * lb
                val g7 = -0.1246f * lr + 1.1329f * lg - 0.0083f * lb
                val b7 = -0.0182f * lr - 0.1006f * lg + 1.1187f * lb
                OPAQUE or (oetf(r7) shl 16) or (oetf(g7) shl 8) or oetf(b7)
            }
            i += 3
        }
    }

    /** Code value (clipped to 0..1) → light relative to [REFERENCE_WHITE]; HDR only. */
    fun light(code: Float, exact: Boolean = false): Float {
        val c = code.coerceIn(0f, 1f)
        if (exact) return (if (this == PQ) pqLight(c.toDouble()) else hlgLight(c.toDouble())).toFloat()
        val table = if (this == PQ) PQ_FINE else HLG_FINE
        val f = c * FINE_STEPS; val k = minOf(f.toInt(), FINE_STEPS - 1)
        return table[k] + (table[k + 1] - table[k]) * (f - k)
    }

    companion object {
        private const val OPAQUE = 0xff000000.toInt()
        private const val FINE_STEPS = 4096

        private fun pqLight(code: Double): Double {
            val p = code.pow(1 / 78.84375)
            val nits = 10_000 * (maxOf(p - 0.8359375, 0.0) / (18.8515625 - 18.6875 * p)).pow(1 / 0.1593017578125)
            return nits / REFERENCE_WHITE
        }

        private fun hlgLight(code: Double): Double {
            val scene = if (code <= 0.5) code * code / 3 else (exp((code - 0.55991073) / 0.17883277) + 0.28466892) / 12
            return 1000 * scene.pow(1.2) / REFERENCE_WHITE
        }

        private val PQ_FINE = FloatArray(FINE_STEPS + 1) { pqLight(it.toDouble() / FINE_STEPS).toFloat() }
        private val HLG_FINE = FloatArray(FINE_STEPS + 1) { hlgLight(it.toDouble() / FINE_STEPS).toFloat() }

        private fun code8(v: Float): Int = Math.round(v.coerceIn(0f, 1f) * 255)

        /** BT.2408: HDR's diffuse white, mapped to sRGB white. */
        const val REFERENCE_WHITE = 203f

        /** PQ code value (0..255) → light relative to [REFERENCE_WHITE]. */
        private val PQ_LIGHT = FloatArray(256) { i ->
            val p = (i / 255.0).pow(1 / 78.84375)
            val nits = 10_000 * (maxOf(p - 0.8359375, 0.0) / (18.8515625 - 18.6875 * p)).pow(1 / 0.1593017578125)
            (nits / REFERENCE_WHITE).toFloat()
        }

        /** HLG code value → light relative to [REFERENCE_WHITE], on a 1000-nit display (system gamma 1.2, per channel). */
        private val HLG_LIGHT = FloatArray(256) { i ->
            val x = i / 255.0
            val scene = if (x <= 0.5) x * x / 3 else (exp((x - 0.55991073) / 0.17883277) + 0.28466892) / 12
            (1000 * scene.pow(1.2) / REFERENCE_WHITE).toFloat()
        }

        /** Linear light 0..1 (clipped) → sRGB 0..255, a 4096-step table. */
        private val SRGB = IntArray(4096) { i ->
            val l = i / 4095.0
            val v = if (l <= 0.0031308) 12.92 * l else 1.055 * l.pow(1 / 2.4) - 0.055
            Math.round(v * 255).toInt()
        }

        private fun oetf(l: Float): Int = SRGB[(l.coerceIn(0f, 1f) * 4095).toInt()]
    }
}

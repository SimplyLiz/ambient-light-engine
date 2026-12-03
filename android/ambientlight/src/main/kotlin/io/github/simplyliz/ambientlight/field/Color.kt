package io.github.simplyliz.ambientlight.field

import kotlin.math.cbrt
import kotlin.math.pow

/**
 * sRGB code values, linear light and Oklab (Björn Ottosson, 2020). What runs per pixel goes through tables, what runs
 * once per field may be exact.
 */
object Color {
    /** sRGB code 0..255 → linear light 0..1 (IEC 61966-2-1). */
    val DECODE = FloatArray(256) { i ->
        val v = i / 255.0
        (if (v <= 0.04045) v / 12.92 else ((v + 0.055) / 1.055).pow(2.4)).toFloat()
    }

    /** Midpoints between neighbouring [DECODE] values: [encode] rounds to the nearest code in linear light. */
    private val MID = FloatArray(255) { (DECODE[it] + DECODE[it + 1]) / 2 }

    /** Linear light (clipped to 0..1) → the sRGB code whose light is nearest; exact inverse of [DECODE]. */
    fun encode(l: Float): Int {
        var lo = 0; var hi = 255 // answer: number of midpoints below l
        while (lo < hi) {
            val m = (lo + hi) ushr 1
            if (MID[m] < l) lo = m + 1 else hi = m
        }
        return lo
    }

    /** Relative luminance of linear BT.709 / sRGB primaries. */
    fun luminance(r: Float, g: Float, b: Float): Float = 0.2126f * r + 0.7152f * g + 0.0722f * b

    // cube root by table for the per-pixel path: a fine segment near black and a coarse one above, linear interpolation
    private const val SPLIT = 1f / 64
    private const val STEPS = 1024
    private val CBRT_FINE = FloatArray(STEPS + 1) { cbrt(it * SPLIT / STEPS.toDouble()).toFloat() }
    private val CBRT_COARSE = FloatArray(STEPS + 1) { cbrt(SPLIT + it * (1 - SPLIT) / STEPS.toDouble()).toFloat() }

    /** Cube root of [x] in 0..1 (clipped) from tables, max error about 2e-4 above 1e-4. */
    fun cbrtFast(x: Float): Float {
        if (x <= 0f) return 0f
        if (x >= 1f) return 1f
        return if (x < SPLIT) {
            val f = x / SPLIT * STEPS; val i = f.toInt()
            CBRT_FINE[i] + (CBRT_FINE[minOf(i + 1, STEPS)] - CBRT_FINE[i]) * (f - i)
        } else {
            val f = (x - SPLIT) / (1 - SPLIT) * STEPS; val i = f.toInt()
            CBRT_COARSE[i] + (CBRT_COARSE[minOf(i + 1, STEPS)] - CBRT_COARSE[i]) * (f - i)
        }
    }

    /** Linear RGB → Oklab into [out] (L, a, b). [fast]: table cube root for per-pixel use. */
    fun oklab(r: Float, g: Float, b: Float, out: FloatArray, fast: Boolean = false) {
        val l = 0.4122214708f * r + 0.5363325363f * g + 0.0514459929f * b
        val m = 0.2119034982f * r + 0.6806995451f * g + 0.1073969566f * b
        val s = 0.0883024619f * r + 0.2817188376f * g + 0.6299787005f * b
        val l_ = if (fast) cbrtFast(l) else cbrt(l); val m_ = if (fast) cbrtFast(m) else cbrt(m); val s_ = if (fast) cbrtFast(s) else cbrt(s)
        out[0] = 0.2104542553f * l_ + 0.7936177850f * m_ - 0.0040720468f * s_
        out[1] = 1.9779984951f * l_ - 2.4285922050f * m_ + 0.4505937099f * s_
        out[2] = 0.0259040371f * l_ + 0.7827717662f * m_ - 0.8086757660f * s_
    }

    /** Oklab → linear RGB into [out], unclipped (may leave 0..1 outside the sRGB gamut). */
    fun linear(lab0: Float, a: Float, b: Float, out: FloatArray) {
        val l_ = lab0 + 0.3963377774f * a + 0.2158037573f * b
        val m_ = lab0 - 0.1055613458f * a - 0.0638541728f * b
        val s_ = lab0 - 0.0894841775f * a - 1.2914855480f * b
        val l = l_ * l_ * l_; val m = m_ * m_ * m_; val s = s_ * s_ * s_
        out[0] = 4.0767416621f * l - 3.3077115913f * m + 0.2309699292f * s
        out[1] = -1.2684380046f * l + 2.6097574011f * m - 0.3413193965f * s
        out[2] = -0.0041960863f * l - 0.7034186147f * m + 1.7076147010f * s
    }

    /** sRGB codes → Oklab into [out], exact. */
    fun oklab8(r: Int, g: Int, b: Int, out: FloatArray) = oklab(DECODE[r], DECODE[g], DECODE[b], out)
}

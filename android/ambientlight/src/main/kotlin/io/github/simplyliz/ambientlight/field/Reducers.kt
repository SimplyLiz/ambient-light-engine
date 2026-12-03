package io.github.simplyliz.ambientlight.field

import io.github.simplyliz.ambientlight.FieldReducer
import io.github.simplyliz.ambientlight.Side
import io.github.simplyliz.ambientlight.field.Color.DECODE
import kotlin.math.pow

/*
 * Experimental field reducers B–F. A, the sRGB mean (production until 2.12.2026), is FieldReducer.SRGB_MEAN.
 * Each instance keeps its own scratch arrays: one instance per EdgeColors, not thread-safe, no allocation per call.
 */

/** B: mean in linear light (sRGB decode by table → mean → nearest sRGB code). */
class LinearMean : FieldReducer {
    override fun reduce(argb: IntArray, width: Int, x0: Int, x1: Int, y0: Int, y1: Int, side: Side, out: IntArray) {
        var r = 0.0; var g = 0.0; var b = 0.0
        for (y in y0 until y1) {
            var i = y * width + x0
            for (x in x0 until x1) {
                val p = argb[i++]
                r += DECODE[p shr 16 and 0xff]; g += DECODE[p shr 8 and 0xff]; b += DECODE[p and 0xff]
            }
        }
        val n = (x1 - x0).toDouble() * (y1 - y0)
        out[0] = Color.encode((r / n).toFloat()); out[1] = Color.encode((g / n).toFloat()); out[2] = Color.encode((b / n).toFloat())
    }
}

/**
 * C: linear-light mean, weighted by distance from the screen edge. The column (row) at distance d from the edge, in a
 * patch d_max deep, weighs 2^(−t / [halfLife]) with t = (d + 0.5) / d_max: the weight halves every [halfLife] of the
 * strip's depth (0.35: the outermost column weighs about 7× the innermost).
 */
class EdgeWeighted(private val halfLife: Float = 0.35f) : FieldReducer {
    private var weights = FloatArray(64)
    private var depth = -1

    override fun reduce(argb: IntArray, width: Int, x0: Int, x1: Int, y0: Int, y1: Int, side: Side, out: IntArray) {
        val horizontal = side == Side.LEFT || side == Side.RIGHT
        val d = if (horizontal) x1 - x0 else y1 - y0
        if (d != depth) {
            if (weights.size < d) weights = FloatArray(d * 2)
            for (k in 0 until d) weights[k] = 2.0.pow(-((k + 0.5) / d) / halfLife).toFloat()
            depth = d
        }
        var r = 0.0; var g = 0.0; var b = 0.0; var wSum = 0.0
        for (y in y0 until y1) {
            var i = y * width + x0
            for (x in x0 until x1) {
                val k = when (side) { Side.LEFT -> x - x0; Side.RIGHT -> x1 - 1 - x; Side.TOP -> y - y0; Side.BOTTOM -> y1 - 1 - y }
                val w = weights[k]
                val p = argb[i++]
                r += w * DECODE[p shr 16 and 0xff]; g += w * DECODE[p shr 8 and 0xff]; b += w * DECODE[p and 0xff]
                wSum += w
            }
        }
        out[0] = Color.encode((r / wSum).toFloat()); out[1] = Color.encode((g / wSum).toFloat()); out[2] = Color.encode((b / wSum).toFloat())
    }
}

/**
 * D: dominant colour. Pixels go into a histogram of their sRGB code values, [bits] bits per channel (3: 8 levels of
 * 32 codes, 512 bins). The bin with the most pixels wins (score = count × (1 + [chromaWeight] × chroma of the bin's
 * centre, chroma = (max − min) / 255); the output is the linear-light mean of its pixels. Bright-detail rule: the
 * output's luminance never exceeds the patch's mean luminance (linear Y); a brighter winner is scaled down to it in
 * linear light, its chromaticity unchanged.
 */
open class Dominant(private val bits: Int = 3, private val chromaWeight: Float = 0f) : FieldReducer {
    private val shift = 8 - bits
    private val bins = 1 shl (3 * bits)
    private val count = IntArray(bins)
    private val sum = FloatArray(bins * 3)
    private val touched = IntArray(bins)
    private val score = FloatArray(bins) { i ->
        val levels = 1 shl bits
        val step = 256f / levels
        val r = (i shr (2 * bits)) * step + step / 2; val g = (i shr bits and levels - 1) * step + step / 2; val b = (i and levels - 1) * step + step / 2
        1f + chromaWeight * (maxOf(r, g, b) - minOf(r, g, b)) / 255f
    }

    /** Results of the last [analyse], linear light: patch mean, winning colour (bounded), winner's pixel share. */
    protected var meanR = 0f; protected var meanG = 0f; protected var meanB = 0f
    protected var domR = 0f; protected var domG = 0f; protected var domB = 0f
    protected var share = 0f

    protected fun analyse(argb: IntArray, width: Int, x0: Int, x1: Int, y0: Int, y1: Int) {
        var nTouched = 0
        var r = 0.0; var g = 0.0; var b = 0.0
        for (y in y0 until y1) {
            var i = y * width + x0
            for (x in x0 until x1) {
                val p = argb[i++]
                val pr = p shr 16 and 0xff; val pg = p shr 8 and 0xff; val pb = p and 0xff
                val bin = (pr shr shift shl (2 * bits)) or (pg shr shift shl bits) or (pb shr shift)
                if (count[bin]++ == 0) touched[nTouched++] = bin
                val lr = DECODE[pr]; val lg = DECODE[pg]; val lb = DECODE[pb]
                sum[bin * 3] += lr; sum[bin * 3 + 1] += lg; sum[bin * 3 + 2] += lb
                r += lr; g += lg; b += lb
            }
        }
        val n = (x1 - x0) * (y1 - y0)
        meanR = (r / n).toFloat(); meanG = (g / n).toFloat(); meanB = (b / n).toFloat()
        var win = touched[0]; var best = -1f
        for (k in 0 until nTouched) {
            val bin = touched[k]
            val s = count[bin] * score[bin]
            if (s > best) { best = s; win = bin }
        }
        val c = count[win].toFloat()
        domR = sum[win * 3] / c; domG = sum[win * 3 + 1] / c; domB = sum[win * 3 + 2] / c
        share = c / n
        // a small bright detail must not become bright room light: no brighter than the patch's mean
        val yDom = Color.luminance(domR, domG, domB); val yMean = Color.luminance(meanR, meanG, meanB)
        if (yDom > yMean && yDom > 0f) { val k = yMean / yDom; domR *= k; domG *= k; domB *= k }
        for (k in 0 until nTouched) {
            val bin = touched[k]
            count[bin] = 0; sum[bin * 3] = 0f; sum[bin * 3 + 1] = 0f; sum[bin * 3 + 2] = 0f
        }
    }

    override fun reduce(argb: IntArray, width: Int, x0: Int, x1: Int, y0: Int, y1: Int, side: Side, out: IntArray) {
        analyse(argb, width, x0, x1, y0, y1)
        out[0] = Color.encode(domR); out[1] = Color.encode(domG); out[2] = Color.encode(domB)
    }
}

/**
 * E: hybrid of the linear mean (B) and the dominant colour (D, with its bright-detail rule), blended in linear light by
 * the colour confidence c = clamp((share − [low]) / ([high] − [low]), 0, 1), share = the winning bin's pixel share.
 * One clear colour (share ≥ [high]) gives D, a scattered patch (share ≤ [low]) gives B.
 */
class Hybrid(private val low: Float = 0.25f, private val high: Float = 0.6f, bits: Int = 3) : Dominant(bits) {
    override fun reduce(argb: IntArray, width: Int, x0: Int, x1: Int, y0: Int, y1: Int, side: Side, out: IntArray) {
        analyse(argb, width, x0, x1, y0, y1)
        val c = ((share - low) / (high - low)).coerceIn(0f, 1f)
        out[0] = Color.encode(meanR + (domR - meanR) * c)
        out[1] = Color.encode(meanG + (domG - meanG) * c)
        out[2] = Color.encode(meanB + (domB - meanB) * c)
    }
}

/**
 * F: luminance and chromaticity apart. Luminance = linear mean Y (as B). Chromaticity = the mean of the pixels'
 * Oklab saturation vectors (a/L, b/L), each weighted by L^[weightPower]: near-black pixels carry almost no weight
 * (a dark background does not grey out a neon line), bright near-white pixels pull the saturation down but cannot
 * turn the hue. The result is (L, L·s) with L chosen so its luminance is the mean Y. No boost: the mean of vectors is
 * never longer than the mean of their lengths, so the result is at most as saturated (C/L) as the weighted pixels;
 * an out-of-gamut result loses chroma, never luminance or hue. [weightPower] 1 is perceptual lightness, 3 is light (Y).
 */
class LumaChroma(private val weightPower: Int = 2) : FieldReducer {
    private val lab = FloatArray(3)
    private val rgb = FloatArray(3)

    override fun reduce(argb: IntArray, width: Int, x0: Int, x1: Int, y0: Int, y1: Int, side: Side, out: IntArray) {
        var r = 0.0; var g = 0.0; var b = 0.0
        var sa = 0.0; var sb = 0.0; var sw = 0.0
        for (y in y0 until y1) {
            var i = y * width + x0
            for (x in x0 until x1) {
                val p = argb[i++]
                val lr = DECODE[p shr 16 and 0xff]; val lg = DECODE[p shr 8 and 0xff]; val lb = DECODE[p and 0xff]
                r += lr; g += lg; b += lb
                Color.oklab(lr, lg, lb, lab, fast = true)
                val l = lab[0]
                if (l > 1e-4f) {
                    val w = when (weightPower) { 1 -> l; 2 -> l * l; else -> l * l * l }
                    sa += w * lab[1] / l; sb += w * lab[2] / l; sw += w
                }
            }
        }
        val n = (x1 - x0).toDouble() * (y1 - y0)
        val yT = Color.luminance((r / n).toFloat(), (g / n).toFloat(), (b / n).toFloat())
        if (yT <= 0f || sw <= 0.0) { out[0] = 0; out[1] = 0; out[2] = 0; return }
        val s0 = (sa / sw).toFloat(); val s1 = (sb / sw).toFloat()
        // start at the Oklab L of the linear mean: exact for a uniform patch, close otherwise
        Color.oklab((r / n).toFloat(), (g / n).toFloat(), (b / n).toFloat(), lab)
        var l = lab[0]
        var k = 1f
        repeat(4) {
            k = fitGamut(l, l * s0, l * s1, 1f)
            Color.linear(l, l * s0 * k, l * s1 * k, rgb)
            val yNow = Color.luminance(rgb[0].coerceIn(0f, 1f), rgb[1].coerceIn(0f, 1f), rgb[2].coerceIn(0f, 1f))
            if (yNow > 0f) l = minOf(1f, l * kotlin.math.cbrt(yT / yNow))
        }
        k = fitGamut(l, l * s0, l * s1, 1f)
        Color.linear(l, l * s0 * k, l * s1 * k, rgb)
        out[0] = Color.encode(rgb[0]); out[1] = Color.encode(rgb[1]); out[2] = Color.encode(rgb[2])
    }

    /** Largest chroma factor ≤ [k] that keeps (L, a·k, b·k) inside linear 0..1, by bisection. */
    private fun fitGamut(l: Float, a: Float, b: Float, k: Float): Float {
        if (inGamut(l, a * k, b * k)) return k
        var lo = 0f; var hi = k
        repeat(12) { val m = (lo + hi) / 2; if (inGamut(l, a * m, b * m)) lo = m else hi = m }
        return lo
    }

    private fun inGamut(l: Float, a: Float, b: Float): Boolean {
        Color.linear(l, a, b, rgb)
        val e = 1e-4f
        return rgb[0] >= -e && rgb[0] <= 1 + e && rgb[1] >= -e && rgb[1] <= 1 + e && rgb[2] >= -e && rgb[2] <= 1 + e
    }
}

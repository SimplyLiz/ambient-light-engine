package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.field.Algorithms
import io.github.simplyliz.ambientlight.EdgeColors
import io.github.simplyliz.ambientlight.Layout
import io.github.simplyliz.ambientlight.field.Color
import kotlin.math.sqrt

/**
 * Automatic metrics per algorithm and clip, in Oklab × 100 (ΔE 1 ≈ a just noticeable step, about 2 is visible).
 * They describe, they do not rank (definitions in android/lab/README.md).
 */
object Metrics {
    val columns = listOf(
        "hue_mean", "hue_p95", "hue_max", "L_mean", "Y_mean", "peak_ratio_p99", "peak_ratio_max",
        "response_frames", "spatial_dE", "quant_noise", "us_per_frame",
    )

    /**
     * Frames where the picture changes so much from the one before that a jump in the output is expected: the mean
     * absolute difference of 16 × 9 block means (sRGB codes, all channels) exceeds [threshold]. Block means, so fine
     * structure moving by a pixel is not a cut.
     */
    fun cuts(clip: Clip, threshold: Double = 20.0): Set<Int> {
        val blocks = clip.srgb.map { blockMeans(it, clip.width, clip.height) }
        return (1 until blocks.size).filter { k ->
            blocks[k].indices.sumOf { Math.abs(blocks[k][it] - blocks[k - 1][it]) } / blocks[k].size > threshold
        }.toSet()
    }

    private fun blockMeans(px: IntArray, w: Int, h: Int): DoubleArray {
        val bx = 16; val by = 9
        val out = DoubleArray(bx * by * 3); val n = IntArray(bx * by)
        for (y in 0 until h) for (x in 0 until w) {
            val b = (y * by / h) * bx + x * bx / w
            val p = px[y * w + x]
            out[b * 3] += (p shr 16 and 0xff).toDouble(); out[b * 3 + 1] += (p shr 8 and 0xff).toDouble(); out[b * 3 + 2] += (p and 0xff).toDouble()
            n[b]++
        }
        for (i in out.indices) out[i] /= maxOf(1, n[i / 3])
        return out
    }

    private fun lab(c: IntArray) = FloatArray(3).also { Color.oklab8(c[0], c[1], c[2], it); for (k in 0..2) it[k] *= 100f }
    private fun dE(a: FloatArray, b: FloatArray) = sqrt(((a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2])).toDouble())
    private fun lum(c: IntArray) = Color.luminance(Color.DECODE[c[0]], Color.DECODE[c[1]], Color.DECODE[c[2]]).toDouble()
    private fun pct(xs: List<Double>, p: Double) = if (xs.isEmpty()) 0.0 else xs.sorted()[((xs.size - 1) * p).toInt()]

    /**
     * [reference]: algorithm B over the same clip; its luminance per field is the patch's mean luminance (linear Y)
     * against which [run]'s peaks are measured.
     */
    fun of(clip: Clip, run: Run, reference: Run, layout: Layout, cuts: Set<Int>): Map<String, Double> {
        val n = clip.frames.size
        val labs = List(n) { f -> List(4) { s -> run.side(f, s).map(::lab) } }
        // hue/chroma change between consecutive frames that are not a cut
        val hue = ArrayList<Double>()
        for (f in 1 until n) if (f !in cuts) for (s in 0 until 4) for (i in labs[f][s].indices) {
            val a = labs[f - 1][s][i]; val b = labs[f][s][i]
            hue += sqrt(((a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2])).toDouble())
        }
        val all = (0 until n).flatMap { f -> (0 until 4).flatMap { s -> run.side(f, s).toList() } }
        val ratios = (0 until n).flatMap { f -> (0 until 4).flatMap { s -> run.side(f, s).indices.mapNotNull { i ->
            val ref = lum(reference.side(f, s)[i])
            if (ref < 0.002) null else lum(run.side(f, s)[i]) / ref
        } } }
        // frames until the output is within 10 % of the step to where it settles after a cut
        val response = ArrayList<Double>()
        val sorted = cuts.sorted()
        for (k in sorted) {
            val next = sorted.firstOrNull { it > k } ?: n
            val settle = minOf(next - 1, k + 10, n - 1)
            for (s in 0 until 4) for (i in labs[k][s].indices) {
                val step = dE(labs[k - 1][s][i], labs[settle][s][i])
                if (step < 5) continue
                val j = (k..settle).first { dE(labs[it][s][i], labs[settle][s][i]) <= 0.1 * step }
                response += (j - k).toDouble()
            }
        }
        val spatial = ArrayList<Double>()
        for (f in 0 until n) for (s in 0 until 4) for (i in 1 until labs[f][s].size) spatial += dE(labs[f][s][i - 1], labs[f][s][i])
        return mapOf(
            "hue_mean" to hue.averageOrZero(), "hue_p95" to pct(hue, 0.95), "hue_max" to (hue.maxOrNull() ?: 0.0),
            "L_mean" to labs.flatMap { it.flatten() }.map { it[0].toDouble() }.averageOrZero(),
            "Y_mean" to all.map(::lum).averageOrZero(),
            "peak_ratio_p99" to pct(ratios, 0.99), "peak_ratio_max" to (ratios.maxOrNull() ?: 0.0),
            "response_frames" to response.averageOrZero(),
            "spatial_dE" to spatial.averageOrZero(),
            "quant_noise" to quantNoise(clip, run.algo, layout),
            "us_per_frame" to run.nsPerFrame / 1000.0,
        )
    }

    /**
     * 8-bit output jitter on static input: the clip's first frame (before transfer) with Gaussian noise of sd [sigma]
     * code values per channel, [copies] times; the standard deviation of each output channel, averaged over fields.
     */
    fun quantNoise(clip: Clip, algo: String, layout: Layout, sigma: Double = 2.0, copies: Int = 32): Double {
        val rng = Generator.Lcg(12345)
        val base = clip.frames[0]
        val outs = List(copies) {
            val px = IntArray(base.size) { i ->
                val p = base[i]
                fun ch(s: Int) = ((p shr s and 0xff) + rng.gauss() * sigma).let { Math.round(it).toInt().coerceIn(0, 255) }
                (0xff shl 24) or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
            }
            clip.transfer.toSrgb(px)
            // fresh instance each time: no bars, only the reducer's response to the noise
            EdgeColors(layout, reducer = Algorithms.all.getValue(algo).second()).compute(px, clip.width, clip.height, 0)
                .let { e -> listOf(e.left, e.right, e.top, e.bottom).flatMap { it.toList() } }
        }
        val sds = ArrayList<Double>()
        for (i in outs[0].indices) for (k in 0..2) {
            val v = outs.map { it[i][k].toDouble() }
            val m = v.average()
            sds += sqrt(v.sumOf { (it - m) * (it - m) } / v.size)
        }
        return sds.averageOrZero()
    }

    private fun List<Double>.averageOrZero() = if (isEmpty()) 0.0 else average()
}

package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.ColorCorrection
import io.github.simplyliz.ambientlight.Transfer
import io.github.simplyliz.ambientlight.YCbCrMatrix
import java.io.File
import java.util.Locale
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor

/**
 * E1b offline check: a TV dump of a patch clip against the clip's pattern JSON (make_clips.py). Per patch the mean
 * code values of its inner part over all frames, before and after [ColorCorrection], against the encoded codes; and
 * the sRGB that [Transfer]'s float path makes of them against the expected sRGB (SDR: the codes, HDR: `srgb8`).
 */
object Validate {
    class Patch(val name: String, val expected: DoubleArray, val raw: DoubleArray, val corrected: DoubleArray,
                val srgbExpected: IntArray, val srgbRaw: IntArray, val srgbCorrected: IntArray) {
        val grey get() = expected[0] == expected[1] && expected[1] == expected[2]
        fun err(v: DoubleArray) = (0..2).maxOf { abs(v[it] - expected[it]) }
        fun srgbErr(v: IntArray) = (0..2).maxOf { abs(v[it] - srgbExpected[it]) }
    }

    class Result(val dump: Dump, val patches: List<Patch>) {
        private fun List<Patch>.mx(f: (Patch) -> Double) = if (isEmpty()) 0.0 else maxOf(f)
        val rawMax get() = patches.mx { it.err(it.raw) }
        val corrMax get() = patches.mx { it.err(it.corrected) }
        val rawMean get() = patches.sumOf { it.err(it.raw) } / patches.size
        val corrMean get() = patches.sumOf { it.err(it.corrected) } / patches.size
        val greyMax get() = patches.filter { it.grey }.mx { it.err(it.corrected) }
        /** How far the correction moved a grey patch: should be 0 (it maps greys onto themselves). */
        val greyShift get() = patches.filter { it.grey }.mx { p -> (0..2).maxOf { abs(p.corrected[it] - p.raw[it]) } }
        val srgbRawMax get() = patches.mx { it.srgbErr(it.srgbRaw).toDouble() }
        val srgbRawMean get() = patches.sumOf { it.srgbErr(it.srgbRaw) }.toDouble() / patches.size
        val srgbCorrMean get() = patches.sumOf { it.srgbErr(it.srgbCorrected) }.toDouble() / patches.size
        val srgbCorrMax get() = patches.mx { it.srgbErr(it.srgbCorrected).toDouble() }
    }

    fun run(dumpDir: File, patternJson: File): Result {
        val dump = Dump.read(dumpDir)
        val clip = dump.clip
        val pattern = Json.parse(patternJson.readText()).obj()
        val sw = pattern["width"].num(); val sh = pattern["height"].num()
        val m = ColorCorrection.matrix(YCbCrMatrix.BT601, dump.video, io.github.simplyliz.ambientlight.ColorRange.LIMITED)
        val codes = clip.floatCodes()
        val patches = pattern["regions"].arr().map { it.obj() }.filter { it.containsKey("code") }.map { r ->
            val rect = r["rect"].arr().map { it.num() }
            val px0 = rect[0] * clip.width / sw; val px1 = (rect[0] + rect[2]) * clip.width / sw
            val py0 = rect[1] * clip.height / sh; val py1 = (rect[1] + rect[3]) * clip.height / sh
            val mx = maxOf(1.0, (px1 - px0) / 4); val my = maxOf(1.0, (py1 - py0) / 4)
            val x0 = ceil(px0 + mx).toInt(); val x1 = maxOf(x0 + 1, floor(px1 - mx).toInt())
            val y0 = ceil(py0 + my).toInt(); val y1 = maxOf(y0 + 1, floor(py1 - my).toInt())
            val sum = DoubleArray(3); var n = 0
            for (f in codes) for (y in y0 until y1) for (x in x0 until x1) {
                val i = 3 * (y * clip.width + x); for (c in 0..2) sum[c] += f[i + c]; n++
            }
            val raw = DoubleArray(3) { sum[it] / n }
            val cor = FloatArray(3) { raw[it].toFloat() }.also { if (m != null) ColorCorrection.apply(m, it, 0) }
            val expected = r["code"].arr().map { it.num() }.toDoubleArray()
            val srgbExp = (if (clip.transfer == Transfer.SDR) r["code8"] else r["srgb8"]).arr().map { it.num().toInt() }.toIntArray()
            Patch(r["name"] as String, expected, raw, DoubleArray(3) { cor[it].toDouble() }, srgbExp,
                srgb(clip.transfer, raw.map { it.toFloat() }.toFloatArray()), srgb(clip.transfer, cor))
        }
        return Result(dump, patches)
    }

    private fun srgb(t: Transfer, rgb: FloatArray): IntArray {
        val out = IntArray(1); t.toSrgb(rgb.copyOf(), 1, null, out, exact = true)
        return intArrayOf(out[0] shr 16 and 0xff, out[0] shr 8 and 0xff, out[0] and 0xff)
    }

    /** Every dump under [dirs] whose clip JSON is in [patterns]; a table, and per patch with [detail]. */
    fun report(dirs: List<File>, patterns: File, detail: Boolean) {
        val dumps = dirs.flatMap { d -> if (Dump.isDump(d)) listOf(d) else d.walkTopDown().filter { Dump.isDump(it) }.toList() }
            .filter { "patches" in it.name || "validate" in it.name }.sortedBy { it.name }
        println("dump                                     video   n  code max raw→corr (mean raw→corr)  grey max/shift  sRGB max raw→corr (mean)")
        for (d in dumps) {
            val json = File(patterns, d.name.substringBefore('_') + ".json")
            if (!json.exists()) { println("${d.name}: no ${json.name}"); continue }
            val r = run(d, json)
            println(String.format(Locale.ROOT, "%-40s %-6s %2d  %.3f → %.3f (%.3f → %.3f)    %.3f/%.1e    %3.0f → %3.0f (%4.1f → %4.1f)",
                d.name.take(40), r.dump.video.name.removePrefix("BT") + if (r.dump.inferred) "*" else "", r.patches.size,
                r.rawMax, r.corrMax, r.rawMean, r.corrMean, r.greyMax, r.greyShift, r.srgbRawMax, r.srgbCorrMax, r.srgbRawMean, r.srgbCorrMean))
            if (detail) for (p in r.patches) println(String.format(Locale.ROOT, "   %-12s exp %s raw %s corr %s  sRGB exp %s raw %s corr %s",
                p.name, f3(p.expected), f3(p.raw), f3(p.corrected), p.srgbExpected.joinToString(","), p.srgbRaw.joinToString(","), p.srgbCorrected.joinToString(",")))
        }
        println("* matrix inferred from name/transfer (dump without correction label)")
    }

    private fun f3(v: DoubleArray) = v.joinToString(",") { String.format(Locale.ROOT, "%.3f", it) }
}

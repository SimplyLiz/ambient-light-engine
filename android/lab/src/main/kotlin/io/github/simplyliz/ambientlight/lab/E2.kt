package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.ColorCorrection
import io.github.simplyliz.ambientlight.ColorRange
import io.github.simplyliz.ambientlight.Layout
import io.github.simplyliz.ambientlight.YCbCrMatrix
import io.github.simplyliz.ambientlight.field.Color
import java.io.File
import java.util.Locale
import kotlin.math.sqrt

/**
 * E2 re-evaluation (android/lab/README.md): algorithms A–F on the same TV dumps, as captured (matrix off) and
 * corrected (matrix on). Per dump and algorithm: how far the correction moves the output (ΔE Oklab ×100, mean/max
 * over fields and frames), mean chroma off/on, the lab's metrics off/on, and for patch clips the distance to the same
 * algorithm on the ideal picture (the pattern's codes per pixel, `dE_truth`). No winner is picked.
 */
object E2 {
    private val KEEP = listOf("hue_mean", "hue_p95", "L_mean", "Y_mean", "peak_ratio_p99", "spatial_dE")

    fun run(dirs: List<File>, out: File, algos: List<String>, layout: Layout, patterns: File = File("build/ambilight-lab/tv-clips")) {
        val dumps = dirs.flatMap { d -> if (Dump.isDump(d)) listOf(d) else d.walkTopDown().filter { Dump.isDump(it) }.toList() }
            .filter { "-linear" !in it.name && "bt2020" !in it.name }.sortedBy { it.name }
        require(dumps.isNotEmpty()) { "no dumps in $dirs" }
        out.mkdirs()
        val csv = StringBuilder("dump,algo,matrix,shift_mean,shift_max,chroma,dE_truth," + KEEP.joinToString(",") + "\n")
        println("dump                                   algo  shift mean/max  chroma off→on  dE_truth off→on  L off→on  hue_mean off→on")
        for (d in dumps) {
            val dump = Dump.read(d)
            val off = dump.clip
            val m = ColorCorrection.matrix(YCbCrMatrix.BT601, dump.video, ColorRange.LIMITED)
            val on = off.withMatrix(m, "+matrix")
            val truth = File(patterns, d.name.substringBefore('_') + ".json").takeIf { it.exists() && ("patches" in d.name || "validate" in d.name) }
                ?.let { truthClip(off, it) }
            val refOff = Replay.run(off, "B", layout, warmups = 0); val refOn = Replay.run(on, "B", layout, warmups = 0)
            val cutsOff = Metrics.cuts(off); val cutsOn = Metrics.cuts(on)
            for (a in algos) {
                val rOff = Replay.run(off, a, layout, warmups = 1); val rOn = Replay.run(on, a, layout, warmups = 1)
                val mOff = Metrics.of(off, rOff, refOff, layout, cutsOff); val mOn = Metrics.of(on, rOn, refOn, layout, cutsOn)
                val shifts = fields(rOff).zip(fields(rOn)).map { (x, y) -> dE(x, y) }
                val rTruth = truth?.let { Replay.run(it, a, layout, warmups = 0) }
                fun truthErr(r: Run) = rTruth?.let { t -> fields(r).zip(fields(t, r.edges.size)).map { (x, y) -> dE(x, y) }.average() }
                val tOff = truthErr(rOff); val tOn = truthErr(rOn)
                val cOff = fields(rOff).map(::chroma).average(); val cOn = fields(rOn).map(::chroma).average()
                for ((label, met, c, t) in listOf(Quad("off", mOff, cOff, tOff), Quad("on", mOn, cOn, tOn)))
                    csv.append("${dump.clip.name},$a,$label,${f(shifts.average())},${f(shifts.max())},${f(c)},${t?.let(::f) ?: ""}," +
                        KEEP.joinToString(",") { f(met.getValue(it)) } + "\n")
                println(String.format(Locale.ROOT, "%-38s %-4s  %5.1f / %5.1f   %5.1f → %5.1f   %s   %4.1f → %4.1f  %4.2f → %4.2f",
                    dump.clip.name.take(38), a, shifts.average(), shifts.max(), cOff, cOn,
                    if (tOff != null) String.format(Locale.ROOT, "%5.1f → %5.1f", tOff, tOn) else "      –      ",
                    mOff.getValue("L_mean"), mOn.getValue("L_mean"), mOff.getValue("hue_mean"), mOn.getValue("hue_mean")))
            }
        }
        File(out, "e2.csv").writeText(csv.toString())
        println("csv: ${File(out, "e2.csv")}")
    }

    private data class Quad(val a: String, val b: Map<String, Double>, val c: Double, val d: Double?)

    /** Every field of every frame as Oklab ×100; [frames]: repeat a one-frame run that often. */
    private fun fields(r: Run, frames: Int = r.edges.size): List<FloatArray> = (0 until frames).flatMap { f ->
        val e = r.edges[minOf(f, r.edges.size - 1)]
        listOf(e.left, e.right, e.top, e.bottom).flatMap { side -> side.map { c -> FloatArray(3).also { Color.oklab8(c[0], c[1], c[2], it); for (k in 0..2) it[k] *= 100f } } }
    }

    private fun dE(a: FloatArray, b: FloatArray) = sqrt(((a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2])).toDouble())
    private fun chroma(a: FloatArray) = sqrt((a[1] * a[1] + a[2] * a[2]).toDouble())
    private fun f(v: Double) = String.format(Locale.ROOT, "%.3f", v)

    /** The ideal capture of a patch clip: each pixel the code of the region its centre falls in; one frame, float path. */
    private fun truthClip(like: Clip, patternJson: File): Clip {
        val p = Json.parse(patternJson.readText()).obj()
        val sw = p["width"].num(); val sh = p["height"].num()
        val regions = p["regions"].arr().map { it.obj() }.filter { it.containsKey("code") }
        val codes = FloatArray(like.width * like.height * 3)
        for (y in 0 until like.height) for (x in 0 until like.width) {
            val sx = (x + 0.5) * sw / like.width; val sy = (y + 0.5) * sh / like.height
            val r = regions.firstOrNull { reg -> val q = reg["rect"].arr().map { it.num() }; sx >= q[0] && sx < q[0] + q[2] && sy >= q[1] && sy < q[1] + q[3] } ?: continue
            val c = r["code"].arr().map { it.num().toFloat() }
            for (k in 0..2) codes[3 * (y * like.width + x) + k] = c[k]
        }
        val frame = IntArray(like.width * like.height) { 0xff shl 24 }
        return Clip(like.name + "-truth", like.width, like.height, like.transfer, like.fps, listOf(frame), listOf(codes))
    }
}

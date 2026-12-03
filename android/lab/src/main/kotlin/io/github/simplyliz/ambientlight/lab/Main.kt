package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.field.Algorithms
import io.github.simplyliz.ambientlight.EdgeColors
import io.github.simplyliz.ambientlight.Layout
import io.github.simplyliz.ambientlight.Side
import io.github.simplyliz.ambientlight.Transfer
import java.io.File
import java.lang.management.ManagementFactory
import java.util.Locale
import javax.imageio.ImageIO

private const val USAGE = """Ambient light lab (android/lab/README.md). Paths are relative to the working directory (the android/ directory when run through Gradle).
  generate --out DIR [--size 64x36,128x72]              synthetic clips into DIR/<size>/<clip>/
  run --clips DIR --out DIR [--algos A,B,C,D,E,F] [--transfer SDR|PQ|HLG] [--layout 7,7,0,0] [--no-frames]
                                                        replay clips: frames, timelines, metrics, index.html
  demo [--out build/ambilight-lab] [--size 64x36,128x72] generate + run per size
  validate --dumps DIR[,DIR] [--patterns build/ambilight-lab/tv-clips] [--detail]
                                                        E1b: TV dumps of patch clips against their pattern, before/after correction
  e2 --dumps DIR[,DIR] --out DIR [--algos ...]          E2: A-F on the same dumps, uncorrected vs corrected
  bench [--size 64x36,128x72,256x144] [--algos ...]     JVM cost per frame and algorithm"""

fun main(args: Array<String>) {
    val cmd = args.firstOrNull() ?: run { println(USAGE); return }
    val opts = HashMap<String, String>()
    var i = 1
    while (i < args.size) {
        val k = args[i].removePrefix("--")
        if (k == "no-frames" || k == "detail") { opts[k] = "1"; i++; continue }
        opts[k] = args.getOrNull(i + 1) ?: error("--$k needs a value"); i += 2
    }
    val sizes = (opts["size"] ?: if (cmd == "bench") "64x36,128x72,256x144" else "64x36,128x72").split(',').map { s ->
        s.split('x').let { it[0].toInt() to it[1].toInt() }
    }
    val algos = Algorithms.parse(opts["algos"] ?: Algorithms.all.keys.joinToString(","))
    val layout = opts["layout"]?.split(',')?.map { it.trim().toInt() }?.let { Layout(it[0], it[1], it[2], it[3]) } ?: Layout()
    when (cmd) {
        "generate" -> generate(File(opts["out"] ?: error("--out")), sizes)
        "run" -> runReport(File(opts["clips"] ?: error("--clips")), File(opts["out"] ?: error("--out")), algos, layout,
            opts["transfer"]?.let { Transfer.valueOf(it.uppercase()) }, frames = "no-frames" !in opts)
        "demo" -> {
            val out = File(opts["out"] ?: "build/ambilight-lab")
            generate(File(out, "clips"), sizes)
            for ((w, h) in sizes) runReport(File(out, "clips/${w}x$h"), File(out, "report/${w}x$h"), algos, layout, null, frames = "no-frames" !in opts)
        }
        "bench" -> bench(sizes, algos, layout)
        "validate" -> Validate.report((opts["dumps"] ?: error("--dumps")).split(',').map(::File),
            File(opts["patterns"] ?: "build/ambilight-lab/tv-clips"), "detail" in opts)
        "e2" -> E2.run((opts["dumps"] ?: error("--dumps")).split(',').map(::File), File(opts["out"] ?: error("--out")), algos, layout)
        else -> println(USAGE)
    }
}

private fun generate(out: File, sizes: List<Pair<Int, Int>>) {
    for ((w, h) in sizes) for (clip in Generator.all(w, h)) clip.write(File(out, "${w}x$h/${clip.name}"))
    println("clips: $out")
}

internal fun runReport(clipsDir: File, out: File, algos: List<String>, layout: Layout, transfer: Transfer?, frames: Boolean) {
    val dirs = Clip.findAll(clipsDir)
    require(dirs.isNotEmpty()) { "no clips in $clipsDir" }
    out.mkdirs()
    val render = Render(layout)
    // replay and timing one after another (no rendering competing for the CPU), rendering afterwards in parallel
    val replays = dirs.map { d ->
        val clip = Clip.read(d, transfer)
        val runs = algos.map { Replay.run(clip, it, layout) }
        val reference = if ("B" in algos) runs[algos.indexOf("B")] else Replay.run(clip, "B", layout, warmups = 0)
        val cuts = Metrics.cuts(clip)
        val metrics = runs.associate { it.algo to Metrics.of(clip, it, reference, layout, cuts) }
        Triple(clip, runs, ClipResult(clip, algos, cuts, (720 / clip.frames.size).coerceIn(3, 12), metrics))
    }
    replays.parallelStream().forEach { (clip, runs, result) ->
        val dir = File(out, clip.name).apply { mkdirs() }
        File(dir, "frames").deleteRecursively()
        for (r in runs) ImageIO.write(render.timeline(r, result.cuts, result.cellW), "png", File(dir, "timeline-${r.algo}.png"))
        if (frames) {
            File(dir, "frames").mkdirs()
            for (f in clip.frames.indices) {
                val panels = runs.map { r -> render.panel(clip.srgb[f], clip.width, clip.height, r.edges[f], "${r.algo}  ${Algorithms.all.getValue(r.algo).first}") }
                val head = "${clip.name}  ${clip.width}×${clip.height} ${clip.transfer}  frame $f  ${f * clip.frameMs} ms" + if (f in result.cuts) "  CUT" else ""
                ImageIO.write(render.composite(panels, head), "png", File(dir, "frames/f%05d.png".format(f)))
            }
        }
    }
    Report.write(out, replays.map { it.third })
    println("report: ${File(out, "index.html")}")
}

/** Median cost of EdgeColors.compute per frame (bars + 14 fields), and the reducer's own allocation per frame. */
private fun bench(sizes: List<Pair<Int, Int>>, algos: List<String>, layout: Layout) {
    val mx = ManagementFactory.getThreadMXBean() as com.sun.management.ThreadMXBean
    println("size      algo  us/frame (median)  reducer bytes/frame")
    for ((w, h) in sizes) {
        val rng = Generator.Lcg(w * h)
        val base = Generator.generate("gradient-pan", w, h).srgb[0]
        val frame = IntArray(base.size) { i ->
            val p = base[i]
            fun ch(s: Int) = ((p shr s and 0xff) + rng.gauss() * 12).toInt().coerceIn(0, 255)
            (0xff shl 24) or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
        }
        for (a in algos) {
            val reducer = Algorithms.all.getValue(a).second()
            val colors = EdgeColors(layout, reducer = reducer)
            repeat(3000) { colors.compute(frame, w, h, 0) }
            val ns = LongArray(3000) { val t0 = System.nanoTime(); colors.compute(frame, w, h, 0); System.nanoTime() - t0 }
            ns.sort()
            // reducer alone on the 14 default patches (left/right strips), after warm-up
            val out = IntArray(3)
            val dx = maxOf(1, Math.round(w * layout.depth))
            fun fields() { for (f in 0 until 7) { val a0 = h * f / 7; val b0 = h * (f + 1) / 7
                reducer.reduce(frame, w, 0, dx, a0, b0, Side.LEFT, out); reducer.reduce(frame, w, w - dx, w, a0, b0, Side.RIGHT, out) } }
            repeat(2000) { fields() }
            val before = mx.getThreadAllocatedBytes(Thread.currentThread().id)
            repeat(1000) { fields() }
            val bytes = (mx.getThreadAllocatedBytes(Thread.currentThread().id) - before) / 1000.0
            println(String.format(Locale.ROOT, "%-9s %-5s %17.1f  %19.1f", "${w}x$h", a, ns[ns.size / 2] / 1000.0, bytes))
        }
    }
}

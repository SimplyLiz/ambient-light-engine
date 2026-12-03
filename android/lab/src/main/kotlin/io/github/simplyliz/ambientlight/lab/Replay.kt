package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.field.Algorithms
import io.github.simplyliz.ambientlight.EdgeColors
import io.github.simplyliz.ambientlight.Edges
import io.github.simplyliz.ambientlight.Layout

/** One algorithm over one clip: the edges per frame and the median cost of [EdgeColors.compute] (bars included). */
class Run(val algo: String, val edges: List<Edges>, val nsPerFrame: Long) {
    /** Per frame, per side in [SIDES] order, the fields as sRGB triples. */
    fun side(frame: Int, s: Int): Array<IntArray> = edges[frame].let { arrayOf(it.left, it.right, it.top, it.bottom)[s] }

    companion object {
        val SIDES = listOf("left", "right", "top", "bottom")
    }
}

object Replay {
    /** Runs [algo] over [clip]'s sRGB frames with the clip's clock; [warmups] extra passes before timing. */
    fun run(clip: Clip, algo: String, layout: Layout, warmups: Int = 3): Run {
        val factory = Algorithms.all.getValue(algo).second
        repeat(warmups) { pass(clip, layout, factory, null) }
        val ns = LongArray(clip.frames.size)
        val edges = pass(clip, layout, factory, ns)
        return Run(algo, edges, ns.sorted()[ns.size / 2])
    }

    private fun pass(clip: Clip, layout: Layout, factory: () -> io.github.simplyliz.ambientlight.FieldReducer, ns: LongArray?): List<Edges> {
        val colors = EdgeColors(layout, reducer = factory())
        return clip.srgb.mapIndexed { i, px ->
            val t0 = System.nanoTime()
            val e = colors.compute(px, clip.width, clip.height, i * clip.frameMs)
            if (ns != null) ns[i] = System.nanoTime() - t0
            e
        }
    }
}

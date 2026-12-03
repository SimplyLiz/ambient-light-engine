package io.github.simplyliz.ambientlight

/**
 * How many fields each edge is cut into (0 = that edge is not sent). Left and right count from the bottom up,
 * top and bottom from left to right, as a viewer facing the screen sees them. [depth]: how far a field reaches
 * into the picture, as a share of the picture's width (left/right) or height (top/bottom).
 */
data class Layout(val left: Int = 7, val right: Int = 7, val top: Int = 0, val bottom: Int = 0, val depth: Float = 0.15f) {
    init {
        require(left >= 0 && right >= 0 && top >= 0 && bottom >= 0 && left + right + top + bottom > 0) { "at least one field" }
        require(depth > 0f && depth <= 0.5f) { "depth in (0, 0.5]" }
    }
}

/** One frame's edge colours, sRGB 0..255; each array as [Layout] counts it, empty for an edge not sent. */
class Edges(
    val left: Array<IntArray>, val right: Array<IntArray>, val top: Array<IntArray>, val bottom: Array<IntArray>,
    /** Rows / columns at the edges left out as letterbox / pillarbox bars. */
    val bars: Bars,
)

class Bars(val top: Int, val bottom: Int, val left: Int, val right: Int)

/**
 * The edge colours of one small frame: each field its patch reduced by [reducer], by default the plain sRGB mean
 * ([FieldReducer.SRGB_MEAN]). Only the picture counts: rows (letterbox) and columns (pillarbox) at the edges that
 * have been almost black for [blackForMs] are left out. Not thread-safe; one instance per video, fed in frame order.
 */
class EdgeColors(
    private val layout: Layout = Layout(),
    private val blackForMs: Long = 2_000,
    private val reducer: FieldReducer = FieldReducer.SRGB_MEAN,
) {
    /** Per row / column since when it has been almost black, or -1 while it is not. */
    private var rowBlack = LongArray(0)
    private var colBlack = LongArray(0)

    /**
     * [argb]: [width] × [height] pixels as `Bitmap.getPixels` gives them (0xAARRGGBB, rows from the top down),
     * already sRGB. [nowMs]: the clock for the bars' two seconds.
     */
    fun compute(argb: IntArray, width: Int, height: Int, nowMs: Long): Edges {
        if (rowBlack.size != height || colBlack.size != width) {
            rowBlack = LongArray(height) { -1 }
            colBlack = LongArray(width) { -1 }
        }
        for (y in 0 until height) track(rowBlack, y, brightest(argb, y * width, 1, width) <= BLACK, nowMs)
        for (x in 0 until width) track(colBlack, x, brightest(argb, x, width, height) <= BLACK, nowMs)
        // a bar grows from the edge inwards; at most a third each, a black frame is a fade, not a bar
        val bars = Bars(
            top = bar(rowBlack, height, nowMs) { it },
            bottom = bar(rowBlack, height, nowMs) { height - 1 - it },
            left = bar(colBlack, width, nowMs) { it },
            right = bar(colBlack, width, nowMs) { width - 1 - it },
        )
        // the picture between the bars
        val x0 = bars.left; val x1 = width - bars.right
        val y0 = bars.top; val y1 = height - bars.bottom
        val dx = maxOf(1, Math.round((x1 - x0) * layout.depth))
        val dy = maxOf(1, Math.round((y1 - y0) * layout.depth))
        return Edges(
            // left/right: field 0 at the bottom
            left = Array(layout.left) { f -> span(y1, y0, layout.left, f).let { (a, b) -> field(argb, width, x0, x0 + dx, a, b, Side.LEFT) } },
            right = Array(layout.right) { f -> span(y1, y0, layout.right, f).let { (a, b) -> field(argb, width, x1 - dx, x1, a, b, Side.RIGHT) } },
            // top/bottom: field 0 at the left
            top = Array(layout.top) { f -> span(x0, x1, layout.top, f).let { (a, b) -> field(argb, width, a, b, y0, y0 + dy, Side.TOP) } },
            bottom = Array(layout.bottom) { f -> span(x0, x1, layout.bottom, f).let { (a, b) -> field(argb, width, a, b, y1 - dy, y1, Side.BOTTOM) } },
            bars = bars,
        )
    }

    /** Field [f] of [n] from [from] towards [to] (either direction) as an ascending, non-empty range [a, b). */
    private fun span(from: Int, to: Int, n: Int, f: Int): Pair<Int, Int> {
        val p = from + (to - from) * f / n
        val q = from + (to - from) * (f + 1) / n
        val a = minOf(p, q); val b = maxOf(p, q)
        return a to maxOf(b, a + 1)
    }

    private fun track(since: LongArray, i: Int, dark: Boolean, nowMs: Long) {
        since[i] = if (!dark) -1 else if (since[i] < 0) nowMs else since[i]
    }

    private inline fun bar(since: LongArray, size: Int, nowMs: Long, index: (Int) -> Int): Int {
        var n = 0
        while (n < size / 3) {
            val s = since[index(n)]
            if (s < 0 || nowMs - s < blackForMs) break
            n++
        }
        return n
    }

    /** Brightest channel of [count] pixels from [start], [step] apart. */
    private fun brightest(argb: IntArray, start: Int, step: Int, count: Int): Int {
        var max = 0
        var i = start
        repeat(count) {
            val p = argb[i]
            max = maxOf(max, p shr 16 and 0xff, p shr 8 and 0xff, p and 0xff)
            i += step
        }
        return max
    }

    private fun field(argb: IntArray, width: Int, x0: Int, x1: Int, y0: Int, y1: Int, side: Side): IntArray =
        IntArray(3).also { reducer.reduce(argb, width, x0, x1, y0, y1, side, it) }

    companion object {
        /** Brightest channel of a row that still counts as a black bar (compression noise lifts black a little). */
        const val BLACK = 24
    }
}

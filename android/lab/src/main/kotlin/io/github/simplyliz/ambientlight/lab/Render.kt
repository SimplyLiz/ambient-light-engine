package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.Edges
import io.github.simplyliz.ambientlight.Layout
import io.github.simplyliz.ambientlight.field.Color
import java.awt.BasicStroke
import java.awt.Font
import java.awt.RenderingHints
import java.awt.image.BufferedImage
import kotlin.math.exp
import kotlin.math.pow

/**
 * The "virtual light field": the frame in the middle of a dark wall, each field's colour as a glow behind its edge
 * segment. Lamp positions follow the field index along the whole screen edge (as lamps behind a TV do), not the
 * picture inside letterbox bars. The glow is added in linear light, so it looks like light, not paint.
 */
class Render(private val layout: Layout) {
    val panelW = 480
    val panelH = 270
    private val sw = 288
    private val sh = 162
    private val sx = (panelW - sw) / 2
    private val sy = (panelH - sh) / 2
    private val reach = 70f // px for the glow to fall to 1/e away from the screen
    private val wall = 0.004f

    /** Per side, per field: indices of wall pixels it lights and the weights. */
    private class Glow(val idx: IntArray, val w: FloatArray)
    private val glows: List<List<Glow>> = listOf(layout.left, layout.right, layout.top, layout.bottom).mapIndexed { s, n -> glowsFor(s, n) }

    private fun glowsFor(side: Int, n: Int): List<Glow> {
        if (n == 0) return emptyList()
        val vertical = side < 2
        val len = (if (vertical) sh else sw).toFloat() / n
        val idx = List(n) { ArrayList<Int>() }; val ws = List(n) { ArrayList<Float>() }
        val along = FloatArray(n)
        for (py in 0 until panelH) for (px in 0 until panelW) {
            val out = when (side) { 0 -> sx - px - 0.5f; 1 -> px + 0.5f - (sx + sw); 2 -> sy - py - 0.5f; else -> py + 0.5f - (sy + sh) }
            if (out <= 0f) continue
            // position along the edge, in the side's own field order (left/right from the bottom, top/bottom from the left)
            val pos = if (vertical) (sy + sh) - (py + 0.5f) else (px + 0.5f) - sx
            var sum = 0f
            for (f in 0 until n) {
                val d = pos - (f + 0.5f) * len
                along[f] = exp(-(d * d) / (2 * (0.6f * len).pow(2))); sum += along[f]
            }
            val fall = exp(-out / reach)
            for (f in 0 until n) {
                val w = along[f] / sum * fall
                if (w > 1f / 1024) { idx[f] += py * panelW + px; ws[f] += w }
            }
        }
        return List(n) { Glow(idx[it].toIntArray(), ws[it].toFloatArray()) }
    }

    fun panel(frame: IntArray, w: Int, h: Int, edges: Edges, label: String): BufferedImage {
        val r = FloatArray(panelW * panelH) { wall }; val g = r.copyOf(); val b = r.copyOf()
        val sides = arrayOf(edges.left, edges.right, edges.top, edges.bottom)
        for (s in 0 until 4) for ((f, glow) in glows[s].withIndex()) {
            val c = sides[s].getOrNull(f) ?: continue
            val lr = Color.DECODE[c[0]]; val lg = Color.DECODE[c[1]]; val lb = Color.DECODE[c[2]]
            for (k in glow.idx.indices) { val i = glow.idx[k]; val wt = glow.w[k]; r[i] += lr * wt; g[i] += lg * wt; b[i] += lb * wt }
        }
        val px = IntArray(panelW * panelH) { (0xff shl 24) or (enc(r[it]) shl 16) or (enc(g[it]) shl 8) or enc(b[it]) }
        val img = BufferedImage(panelW, panelH, BufferedImage.TYPE_INT_RGB)
        img.setRGB(0, 0, panelW, panelH, px, 0, panelW)
        val src = BufferedImage(w, h, BufferedImage.TYPE_INT_RGB).also { it.setRGB(0, 0, w, h, frame, 0, w) }
        val gr = img.createGraphics()
        gr.setRenderingHint(RenderingHints.KEY_INTERPOLATION, RenderingHints.VALUE_INTERPOLATION_NEAREST_NEIGHBOR)
        gr.drawImage(src, sx, sy, sw, sh, null)
        // the measured strips, inside the bars
        val e = edges.bars
        val kx = sw.toFloat() / w; val ky = sh.toFloat() / h
        val x0 = e.left; val x1 = w - e.right; val y0 = e.top; val y1 = h - e.bottom
        val dx = maxOf(1, Math.round((x1 - x0) * layout.depth)); val dy = maxOf(1, Math.round((y1 - y0) * layout.depth))
        gr.color = java.awt.Color(255, 255, 255, 90)
        gr.stroke = BasicStroke(1f)
        fun rect(a: Int, b: Int, c: Int, d: Int) = gr.drawRect(sx + (a * kx).toInt(), sy + (c * ky).toInt(), ((b - a) * kx).toInt() - 1, ((d - c) * ky).toInt() - 1)
        if (layout.left > 0) rect(x0, x0 + dx, y0, y1)
        if (layout.right > 0) rect(x1 - dx, x1, y0, y1)
        if (layout.top > 0) rect(x0, x1, y0, y0 + dy)
        if (layout.bottom > 0) rect(x0, x1, y1 - dy, y1)
        gr.color = java.awt.Color(230, 230, 230)
        gr.font = Font(Font.SANS_SERIF, Font.BOLD, 14)
        gr.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING, RenderingHints.VALUE_TEXT_ANTIALIAS_ON)
        gr.drawString(label, 8, 18)
        gr.dispose()
        return img
    }

    /** All algorithms' panels for one frame in a grid under a header line. */
    fun composite(panels: List<BufferedImage>, header: String): BufferedImage {
        val cols = minOf(3, panels.size); val rows = (panels.size + cols - 1) / cols
        val head = 24
        val img = BufferedImage(cols * panelW + (cols - 1) * 4, head + rows * panelH + (rows - 1) * 4, BufferedImage.TYPE_INT_RGB)
        val gr = img.createGraphics()
        gr.color = java.awt.Color(40, 40, 46); gr.fillRect(0, 0, img.width, img.height)
        gr.color = java.awt.Color(220, 220, 220)
        gr.font = Font(Font.MONOSPACED, Font.PLAIN, 13)
        gr.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING, RenderingHints.VALUE_TEXT_ANTIALIAS_ON)
        gr.drawString(header, 8, 17)
        panels.forEachIndexed { i, p -> gr.drawImage(p, (i % cols) * (panelW + 4), head + (i / cols) * (panelH + 4), null) }
        gr.dispose()
        return img
    }

    /**
     * Timeline of one algorithm: x = frame ([cellW] px each), y = fields (left and right with the top field first, as
     * on screen; then top and bottom left to right), colour = output. A white tick on top marks a detected cut.
     */
    fun timeline(run: Run, cuts: Set<Int>, cellW: Int): BufferedImage {
        val n = run.edges.size
        val cellH = 10; val tick = 4; val gap = 4
        val sides = (0 until 4).filter { listOf(layout.left, layout.right, layout.top, layout.bottom)[it] > 0 }
        val rows = sides.sumOf { listOf(layout.left, layout.right, layout.top, layout.bottom)[it] }
        val img = BufferedImage(n * cellW, tick + rows * cellH + (sides.size - 1) * gap, BufferedImage.TYPE_INT_RGB)
        val gr = img.createGraphics()
        gr.color = java.awt.Color(40, 40, 46); gr.fillRect(0, 0, img.width, img.height)
        gr.color = java.awt.Color.WHITE
        for (c in cuts) gr.fillRect(c * cellW, 0, maxOf(1, cellW / 2), tick - 1)
        for (f in 0 until n) {
            var y = tick
            for (s in sides) {
                val fields = run.side(f, s)
                for (k in fields.indices) {
                    val c = fields[if (s < 2) fields.size - 1 - k else k]
                    gr.color = java.awt.Color(c[0], c[1], c[2])
                    gr.fillRect(f * cellW, y, cellW, cellH)
                    y += cellH
                }
                y += gap
            }
        }
        gr.dispose()
        return img
    }

    private fun enc(l: Float): Int = SRGB[(l.coerceIn(0f, 1f) * 4095).toInt()]

    companion object {
        private val SRGB = IntArray(4096) { Color.encode(it / 4095f) }
    }
}

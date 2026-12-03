package io.github.simplyliz.ambientlight

/** The picture edge a field sits on; its outer side is the screen's edge. */
enum class Side { LEFT, RIGHT, TOP, BOTTOM }

/**
 * Reduces one field's patch [x0, x1) × [y0, y1) of an ARGB frame (0xAARRGGBB, [width] pixels per row, already sRGB)
 * to one sRGB colour 0..255, written to [out] as r, g, b. [side] says which way the screen's edge lies: the patch's
 * left column for [Side.LEFT], its right column for [Side.RIGHT], its first row for [Side.TOP], its last row for
 * [Side.BOTTOM]. Implementations may keep scratch state (one instance per [EdgeColors]) but must not allocate per call.
 */
fun interface FieldReducer {
    fun reduce(argb: IntArray, width: Int, x0: Int, x1: Int, y0: Int, y1: Int, side: Side, out: IntArray)

    companion object {
        /** Algorithm A, production until 2.12.2026 (now B): the plain rounded mean of the sRGB code values. */
        val SRGB_MEAN = FieldReducer { argb, width, x0, x1, y0, y1, _, out ->
            var r = 0L; var g = 0L; var b = 0L
            for (y in y0 until y1) for (x in x0 until x1) {
                val p = argb[y * width + x]
                r += p shr 16 and 0xff; g += p shr 8 and 0xff; b += p and 0xff
            }
            val n = (x1 - x0).toLong() * (y1 - y0)
            out[0] = ((r + n / 2) / n).toInt(); out[1] = ((g + n / 2) / n).toInt(); out[2] = ((b + n / 2) / n).toInt()
        }
    }
}

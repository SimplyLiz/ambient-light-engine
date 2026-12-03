package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.Transfer
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.roundToInt

/**
 * Synthetic SDR test clips at any capture size, 10 fps. Shapes are defined in picture coordinates (u, v in 0..1) so
 * every size shows the same scene; the fine-structure clip is defined in pixels on purpose.
 */
object Generator {
    val names = listOf(
        "static-patches", "neon-on-black", "skin-tones", "bright-detail", "fine-structure",
        "gradient-pan", "scene-cut", "letterbox-appear", "object-across-edge",
    )

    fun all(w: Int, h: Int): List<Clip> = names.map { generate(it, w, h) }

    fun generate(name: String, w: Int, h: Int): Clip {
        val noise = Lcg(name.hashCode())
        val frames = when (name) {
            "static-patches" -> clip(20, w, h) { _, u, v, _, _ -> PATCHES[(v * 3).toInt().coerceAtMost(2) * 4 + (u * 4).toInt().coerceAtMost(3)] }
            "neon-on-black" -> clip(30, w, h) { t, u, v, x, y ->
                // thin neon tubes near both edges, drifting down one pixel per frame, and a ring in the middle
                val line = maxOf(1, w / 48)
                val drift = (y + t) % h
                when {
                    x in (w * 0.05).toInt() until (w * 0.05).toInt() + line && drift < h * 0.8 -> rgb(255, 20, 200)
                    x in (w * 0.90).toInt() until (w * 0.90).toInt() + line -> rgb(20, 230, 255)
                    v > 0.85 && u < 0.3 && x % 4 < 2 -> rgb(120, 255, 30)
                    kotlin.math.abs(hypot((u - 0.5) * w / h, v - 0.5) - 0.25) < 1.0 / h -> rgb(255, 120, 0)
                    else -> rgb(2, 2, 4)
                }
            }
            "skin-tones" -> clip(20, w, h) { _, u, v, _, _ ->
                // faces of five skin shades in a row over a muted wall, the outer ones cut by the frame
                val face = ((u + 0.1) / 0.24).toInt()
                val cx = -0.1 + face * 0.24 + 0.12
                if (hypot((u - cx) * w / h, (v - 0.5) * 0.8) < 0.17) SKIN[face.coerceIn(0, SKIN.size - 1)]
                else lerp(rgb(70, 80, 90), rgb(110, 100, 90), v)
            }
            "bright-detail" -> clip(40, w, h) { t, u, v, x, y ->
                // a dark night: a 1-px headlight crossing the left strip, a spark on the right blinking every other frame
                val size = maxOf(1, w / 64)
                val hx = (w * 0.04).toInt(); val hy = (h * (0.9 - t * 0.02)).toInt()
                val sx = (w * 0.94).toInt(); val sy = (h * 0.3).toInt()
                when {
                    x in hx until hx + size && y in hy until hy + size -> rgb(255, 250, 220)
                    t % 2 == 0 && x in sx until sx + size && y in sy until sy + size -> rgb(255, 255, 255)
                    else -> lerp(rgb(18, 22, 40), rgb(30, 18, 24), u + 0.2 * v)
                }
            }
            "fine-structure" -> clip(30, w, h) { t, _, v, x, y ->
                // 1-px checker on the left, 1-px lines on the right, both moving one pixel per frame
                when {
                    x < w / 2 && v < 0.5 -> if ((x + y + t) % 2 == 0) rgb(255, 255, 255) else rgb(0, 0, 0)
                    x < w / 2 -> if ((x + y + t) % 2 == 0) rgb(255, 0, 0) else rgb(0, 0, 255)
                    v < 0.5 -> if ((y + t) % 3 == 0) rgb(255, 255, 255) else rgb(10, 10, 10)
                    else -> if ((x + t) % 2 == 0) rgb(0, 220, 0) else rgb(220, 0, 220)
                }
            }
            "gradient-pan" -> clip(60, w, h) { t, u, v, _, _ ->
                // a hue wheel panning right by 1 % of the width per frame
                hue(u * 0.8 + v * 0.2 - t * 0.01, 0.85, 0.9)
            }
            "scene-cut" -> clip(40, w, h) { t, u, v, x, y ->
                val tex = ((x * 31 + y * 17) % 7) * 3
                if (t < 20) lerp(rgb(230, 120 + tex, 30), rgb(120, 40, 10 + tex), v * 0.7 + u * 0.3)
                else lerp(rgb(20, 60 + tex, 200), rgb(10, 20, 60 + tex), v)
            }
            "letterbox-appear" -> clip(60, w, h) { t, u, v, _, y ->
                // full 16:9 for 1 s, then 2.39:1 bars (compression-noise black); EdgeColors accepts them after 2 s
                val bar = (h * 0.125).roundToInt()
                if (t >= 10 && (y < bar || y >= h - bar)) rgb(noise.next() % 9, noise.next() % 9, noise.next() % 9)
                else if (v < 0.5) lerp(rgb(30, 90, 200), rgb(200, 220, 255), v * 2) else lerp(rgb(60, 120, 40), rgb(30, 60, 20), v * 2 - 1)
            }
            "object-across-edge" -> clip(40, w, h) { t, u, v, _, _ ->
                // a red ball rolling from the middle out across the left edge
                val cx = 0.55 - t * 0.02
                if (hypot((u - cx) * w / h, v - 0.55) < 0.2) rgb(220, 30, 40) else lerp(rgb(50, 50, 55), rgb(35, 35, 40), v)
            }
            else -> error("unknown clip $name (known: ${names.joinToString()})")
        }
        return Clip(name, w, h, Transfer.SDR, 10, frames)
    }

    private val PATCHES = intArrayOf(
        rgb(220, 30, 30), rgb(30, 180, 40), rgb(30, 60, 220), rgb(240, 220, 40),
        rgb(40, 210, 220), rgb(210, 40, 200), rgb(250, 140, 20), rgb(110, 40, 160),
        rgb(128, 128, 128), rgb(250, 250, 250), rgb(110, 70, 40), rgb(20, 110, 100),
    )
    private val SKIN = intArrayOf(rgb(255, 224, 196), rgb(234, 192, 160), rgb(198, 140, 100), rgb(141, 85, 54), rgb(90, 56, 37))

    private fun clip(n: Int, w: Int, h: Int, px: (t: Int, u: Double, v: Double, x: Int, y: Int) -> Int): List<IntArray> =
        List(n) { t -> IntArray(w * h) { i -> val x = i % w; val y = i / w; px(t, (x + 0.5) / w, (y + 0.5) / h, x, y) } }

    fun rgb(r: Int, g: Int, b: Int) = (0xff shl 24) or (r.coerceIn(0, 255) shl 16) or (g.coerceIn(0, 255) shl 8) or b.coerceIn(0, 255)

    private fun lerp(a: Int, b: Int, t: Double): Int {
        val k = t.coerceIn(0.0, 1.0)
        fun ch(s: Int) = ((a shr s and 0xff) * (1 - k) + (b shr s and 0xff) * k).roundToInt()
        return rgb(ch(16), ch(8), ch(0))
    }

    /** HSV-like hue wheel, [h] in turns. */
    private fun hue(h: Double, s: Double, v: Double): Int {
        val a = 2 * PI * (h - Math.floor(h))
        fun ch(o: Double) = (255 * v * (1 - s + s * (0.5 + 0.5 * cos(a - o)))).roundToInt()
        return rgb(ch(0.0), ch(2 * PI / 3), ch(4 * PI / 3))
    }


    /** Deterministic 32-bit LCG, independent of the JDK. */
    class Lcg(private var s: Int) {
        fun next(): Int { s = s * 1664525 + 1013904223; return s ushr 24 }
        /** Approximately normal, mean 0, sd 1 (sum of 12 uniforms). */
        fun gauss(): Double { var t = 0.0; repeat(12) { t += next() / 256.0 }; return t - 6 }
    }
}

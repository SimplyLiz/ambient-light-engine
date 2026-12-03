package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.Transfer
import java.awt.image.BufferedImage
import java.io.File
import javax.imageio.ImageIO

/**
 * A clip: frames as PixelCopy would hand them over (0xAARRGGBB, rows top down, before [Transfer]), in time order,
 * [fps] apart. On disk a directory of PNGs (file name order = time order) with an optional sidecar `clip.json`:
 * `{"transfer":"PQ","width":64,"height":36,"fps":10}`; missing keys default to SDR, the PNG's size and 10 fps.
 */
class Clip(
    val name: String, val width: Int, val height: Int, val transfer: Transfer, val fps: Int, val frames: List<IntArray>,
    /** Float code values (r, g, b per pixel) of an F16 dump; then [frames] is their 8-bit rounding, for display only. */
    val codes: List<FloatArray>? = null,
    /** The capture correction ([io.github.simplyliz.ambientlight.ColorCorrection.matrix]); with it or [codes] the float path runs, as on the TV. */
    val matrix: FloatArray? = null,
) {
    /** The frames brought to sRGB, as Capture does before EdgeColors (8-bit path, or the float path like Capture). */
    val srgb: List<IntArray> by lazy {
        if (codes == null && matrix == null) frames.map { it.copyOf().also(transfer::toSrgb) }
        else floatCodes().map { f -> IntArray(width * height).also { transfer.toSrgb(f.copyOf(), width * height, matrix, it) } }
    }

    /** Per frame r, g, b code values: the F16 halves, or the 8-bit codes / 255. */
    fun floatCodes(): List<FloatArray> = codes ?: frames.map { px ->
        FloatArray(px.size * 3).also { f -> px.forEachIndexed { i, p -> f[3 * i] = (p shr 16 and 0xff) / 255f; f[3 * i + 1] = (p shr 8 and 0xff) / 255f; f[3 * i + 2] = (p and 0xff) / 255f } }
    }

    fun withMatrix(m: FloatArray?, suffix: String = "") = Clip(name + suffix, width, height, transfer, fps, frames, codes, m)
    val frameMs: Long get() = 1000L / fps

    fun write(dir: File) {
        dir.mkdirs()
        dir.listFiles { f -> f.name.endsWith(".png") }?.forEach { it.delete() }
        frames.forEachIndexed { i, px -> writePng(px, width, height, File(dir, "%05d.png".format(i))) }
        File(dir, "clip.json").writeText("""{"transfer":"$transfer","width":$width,"height":$height,"fps":$fps}""" + "\n")
    }

    companion object {
        fun read(dir: File, transferOverride: Transfer? = null): Clip {
            if (Dump.isDump(dir)) return Dump.read(dir, transferOverride).clip
            val sidecar = File(dir, "clip.json").takeIf { it.exists() }?.readText().orEmpty()
            fun key(k: String) = Regex("\"$k\"\\s*:\\s*\"?([A-Za-z0-9]+)\"?").find(sidecar)?.groupValues?.get(1)
            val files = dir.listFiles { f -> f.name.lowercase().endsWith(".png") }?.sortedBy { it.name }.orEmpty()
            require(files.isNotEmpty()) { "no PNG frames in $dir" }
            var w = 0; var h = 0
            val frames = files.map { f ->
                val img = ImageIO.read(f) ?: error("unreadable PNG $f")
                if (w == 0) { w = img.width; h = img.height }
                require(img.width == w && img.height == h) { "$f is ${img.width}×${img.height}, the clip is $w×$h" }
                IntArray(w * h).also { img.getRGB(0, 0, w, h, it, 0, w) }
            }
            key("width")?.toInt()?.let { require(it == w) { "clip.json width $it, PNGs $w" } }
            key("height")?.toInt()?.let { require(it == h) { "clip.json height $it, PNGs $h" } }
            val transfer = transferOverride ?: key("transfer")?.let { Transfer.valueOf(it.uppercase()) } ?: Transfer.SDR
            return Clip(dir.name, w, h, transfer, key("fps")?.toInt() ?: 10, frames)
        }

        /** [dir] itself if it holds frames, else each subdirectory that does, by name. */
        fun findAll(dir: File): List<File> {
            fun hasFrames(d: File) = Dump.isDump(d) || d.listFiles { f -> f.name.lowercase().endsWith(".png") }?.isNotEmpty() == true
            if (hasFrames(dir)) return listOf(dir)
            return dir.listFiles { f -> f.isDirectory }?.filter(::hasFrames)?.sortedBy { it.name }.orEmpty()
        }

        fun writePng(argb: IntArray, w: Int, h: Int, file: File) {
            val img = BufferedImage(w, h, BufferedImage.TYPE_INT_RGB)
            img.setRGB(0, 0, w, h, argb, 0, w)
            file.parentFile?.mkdirs()
            ImageIO.write(img, "png", file)
        }
    }
}

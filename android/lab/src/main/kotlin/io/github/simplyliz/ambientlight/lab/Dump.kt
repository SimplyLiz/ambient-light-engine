package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.Half
import io.github.simplyliz.ambientlight.Transfer
import io.github.simplyliz.ambientlight.YCbCrMatrix
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.imageio.ImageIO

/**
 * A raw dump from the TV (`ambientlight-dump/1`, android/README.md): `run.json` plus `frame-*.png`
 * (8 bit) or `frame-*.rgba16f` (half floats, kept unclipped as [Clip.codes]). [video]: the video's YCbCr matrix,
 * from the dump's `correction` label (`video=…`), else [inferred] from the name and transfer (PQ/HLG → BT.2020,
 * a name with `sdr601` → BT.601, other SDR → BT.709).
 */
class Dump(val clip: Clip, val bitmap: String, val video: YCbCrMatrix, val inferred: Boolean) {
    companion object {
        fun isDump(dir: File) = File(dir, "run.json").let { it.exists() && "ambientlight-dump/1" in it.readText() }

        fun read(dir: File, transferOverride: Transfer? = null): Dump {
            val run = Json.parse(File(dir, "run.json").readText()).obj()
            val w = run["width"].num().toInt(); val h = run["height"].num().toInt()
            val transfer = transferOverride ?: Transfer.valueOf((run["transfer"] as String).uppercase())
            val every = (run["every"] as? Number)?.toInt()?.coerceAtLeast(1) ?: 1
            val f16 = run["pixel"] == "rgba16f-le"
            val files = dir.listFiles { f -> f.name.startsWith("frame-") && f.name.endsWith(if (f16) ".rgba16f" else ".png") }
                ?.sortedBy { it.name }.orEmpty()
            require(files.isNotEmpty()) { "no frames in $dir" }
            val codes = if (f16) files.map { readHalves(it, w, h) } else null
            val frames = if (f16) codes!!.map { c -> IntArray(w * h) { i ->
                fun q(v: Float) = Math.round(v.coerceIn(0f, 1f) * 255)
                (0xff shl 24) or (q(c[3 * i]) shl 16) or (q(c[3 * i + 1]) shl 8) or q(c[3 * i + 2]) } }
            else files.map { f -> val img = ImageIO.read(f); IntArray(w * h).also { img.getRGB(0, 0, w, h, it, 0, w) } }
            val name = run["run"] as? String ?: dir.name
            val label = (run["labels"] as? Map<*, *>)?.get("correction") as? String
            val signalled = label?.let { Regex("video=(\\w+)").find(it)?.groupValues?.get(1) }
                ?.let { v -> YCbCrMatrix.entries.firstOrNull { it.name == v } }
            val video = signalled ?: when {
                transfer != Transfer.SDR -> YCbCrMatrix.BT2020
                "sdr601" in name -> YCbCrMatrix.BT601
                else -> YCbCrMatrix.BT709
            }
            val clip = Clip(name, w, h, transfer, maxOf(1, 10 / every), frames, codes)
            return Dump(clip, run["bitmap"] as? String ?: "?", video, signalled == null)
        }

        private fun readHalves(f: File, w: Int, h: Int): FloatArray {
            val b = ByteBuffer.wrap(f.readBytes()).order(ByteOrder.LITTLE_ENDIAN)
            require(b.capacity() == w * h * 8) { "$f: ${b.capacity()} bytes, expected ${w * h * 8}" }
            return FloatArray(w * h * 3) { k -> val p = k / 3; val c = k % 3; Half.toFloat(b.getShort((p * 4 + c) * 2).toInt()) }
        }
    }
}

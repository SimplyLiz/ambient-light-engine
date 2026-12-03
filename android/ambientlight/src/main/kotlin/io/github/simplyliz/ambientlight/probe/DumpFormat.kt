package io.github.simplyliz.ambientlight.probe

import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import java.util.zip.CRC32
import java.util.zip.Deflater

/**
 * The raw frame dump on disk, one directory per run:
 *
 * - `run.json`: what the run is (size, bitmap, transfer, labels), written with the first frame.
 * - `frame-000000.png` (ARGB_8888: the bytes as PixelCopy wrote them, RGBA 8 bit, no colour conversion) or
 *   `frame-000000.rgba16f` (RGBA_F16: width × height × 4 half floats, little endian, rows from the top), each with
 *   `frame-000000.json` beside it (index, size, bitmap, colour space after the copy, transfer, media position, latency).
 *
 * The index counts dumped frames from 0, so the file names sort in frame order.
 */
object DumpFormat {
    const val VERSION = "ambientlight-dump/1"

    fun name(index: Int): String = "frame-%06d".format(index)

    fun frameJson(
        index: Int, copy: Long, file: String, width: Int, height: Int, bitmap: String, colorSpace: String?,
        transfer: String, positionMs: Long?, uptimeMs: Long, latencyUs: Long,
    ): String = Json.write(linkedMapOf(
        "index" to index, "copy" to copy, "file" to file, "width" to width, "height" to height, "bitmap" to bitmap,
        "colorSpace" to colorSpace, "transfer" to transfer, "positionMs" to positionMs, "uptimeMs" to uptimeMs,
        "copyUs" to latencyUs,
    ))

    fun runJson(run: String, width: Int, height: Int, bitmap: String, pixel: String, colorSpace: String?, transfer: String,
                every: Int, labels: Map<String, Any?>): String = Json.write(linkedMapOf(
        "format" to VERSION, "run" to run, "width" to width, "height" to height, "bitmap" to bitmap, "pixel" to pixel,
        "colorSpace" to colorSpace, "transfer" to transfer, "every" to every, "labels" to labels,
    ))

    /** A PNG, 8-bit RGBA, from [rgba] (width × height × 4 bytes, rows from the top), unfiltered, no colour chunks. */
    fun png(rgba: ByteArray, width: Int, height: Int): ByteArray {
        require(rgba.size == width * height * 4) { "rgba: ${rgba.size} bytes for $width×$height" }
        val raw = ByteArray(height * (1 + width * 4))
        for (y in 0 until height) System.arraycopy(rgba, y * width * 4, raw, y * (1 + width * 4) + 1, width * 4)
        val deflater = Deflater(6)
        deflater.setInput(raw); deflater.finish()
        val zipped = ByteArrayOutputStream()
        val buf = ByteArray(8192)
        while (!deflater.finished()) zipped.write(buf, 0, deflater.deflate(buf))
        deflater.end()

        val out = ByteArrayOutputStream()
        out.write(byteArrayOf(0x89.toByte(), 'P'.code.toByte(), 'N'.code.toByte(), 'G'.code.toByte(), 13, 10, 26, 10))
        val ihdr = ByteArrayOutputStream().also { DataOutputStream(it).apply { writeInt(width); writeInt(height); write(byteArrayOf(8, 6, 0, 0, 0)) } }
        chunk(out, "IHDR", ihdr.toByteArray())
        chunk(out, "IDAT", zipped.toByteArray())
        chunk(out, "IEND", ByteArray(0))
        return out.toByteArray()
    }

    private fun chunk(out: ByteArrayOutputStream, type: String, data: ByteArray) {
        val d = DataOutputStream(out)
        d.writeInt(data.size)
        val t = type.toByteArray(Charsets.US_ASCII)
        d.write(t); d.write(data)
        d.writeInt(CRC32().apply { update(t); update(data) }.value.toInt())
    }
}

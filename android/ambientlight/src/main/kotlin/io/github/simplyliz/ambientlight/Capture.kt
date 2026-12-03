package io.github.simplyliz.ambientlight

import android.graphics.Bitmap
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.util.Log
import android.view.PixelCopy
import android.view.SurfaceView
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Copies the picture from [view] with PixelCopy every [intervalMs]: the video keeps its native path (4K, HDR, no GL
 * effect), the copy is [width]×[height], scaled by the system. Everything runs on the thread „ambientlight“, at most
 * one copy is in flight. A copy taken under an older [generation] (before a seek) is thrown away.
 */
internal class Capture(
    private val view: SurfaceView,
    private val width: Int,
    private val height: Int,
    private val intervalMs: Long,
    layout: Layout,
    format: CaptureFormat = CaptureFormat.ARGB_8888,
    /** Measuring only; null in normal use, then nothing of it runs. */
    private val probe: CaptureProbe? = null,
    reducer: FieldReducer = FieldReducer.SRGB_MEAN,
    /** Float path only: decode PQ/HLG by formula instead of the interpolated table. */
    private val exactTransfer: Boolean = false,
    private val onFrame: (Frame) -> Unit,
) {
    private val thread = HandlerThread("ambientlight").apply { start() }
    private val handler = Handler(thread.looper)
    private val bitmap: Bitmap
    private val format: CaptureFormat
    /** The bitmap format PixelCopy really writes ([CaptureFormat.id]). */
    val formatId: String get() = format.id
    init { format.create(width, height).let { (b, f) -> bitmap = b; this.format = f } }
    private val pixels = IntArray(width * height)
    /** The float path (E1b): an F16 copy read as half floats, or the 8-bit copy when it is corrected. */
    private val floats by lazy { FloatArray(width * height * 3) }
    private val halfBytes by lazy { ByteBuffer.allocateDirect(width * height * 8).order(ByteOrder.nativeOrder()) }
    /** A short view over all of [halfBytes]; made at position 0, so it spans the whole buffer whatever the copy does. */
    private val halfView by lazy { halfBytes.rewind(); halfBytes.asShortBuffer() }
    private val halves by lazy { ShortArray(width * height * 4) }
    private val colors = EdgeColors(layout, reducer = reducer)
    private var pending = false
    private var failures = 0
    // diagnostics since the last stats()
    @Volatile private var used = 0
    @Volatile private var failed = 0
    @Volatile private var slowestUs = 0L
    @Volatile private var last: Edges? = null

    /** Frames go out: the video plays and the surface shows the current position. */
    @Volatile var open = false
    /** Raised on every seek; a copy requested before it shows the old picture. */
    @Volatile var generation = 0
    @Volatile var transfer = Transfer.SDR
    /** The YCbCr correction for this video on this copy path ([ColorCorrection.matrix]), null for none. */
    @Volatile var correction: FloatArray? = null
    @Volatile var clock: PositionClock? = null

    private val tick = object : Runnable {
        override fun run() {
            handler.postDelayed(this, intervalMs)
            if (!open || pending || !view.holder.surface.isValid) return
            val gen = generation
            val positionMs = clock?.now()
            pending = true
            val t0 = SystemClock.elapsedRealtimeNanos()
            try {
                PixelCopy.request(view, bitmap, { result -> copied(result, gen, positionMs, t0) }, handler)
            } catch (e: IllegalArgumentException) {
                // the surface went away between the check and the request (or the lab's bitmap is refused)
                pending = false
                probe?.copied(CaptureProbe.REJECTED, 0)
            }
        }
    }

    private fun copied(result: Int, gen: Int, positionMs: Long?, t0: Long) {
        pending = false
        val latencyNs = SystemClock.elapsedRealtimeNanos() - t0
        slowestUs = maxOf(slowestUs, latencyNs / 1000)
        probe?.copied(result, latencyNs)
        if (result != PixelCopy.SUCCESS) {
            failed++
            // SOURCE_NO_DATA is normal before the first frame; anything lasting (a secure surface) is logged now and then
            if (++failures % 50 == 1) Log.w(AmbientLight.TAG, "PixelCopy result $result ($failures failures)")
            return
        }
        if (!open || gen != generation) return
        val p = probe
        val e0 = if (p != null) { p.frame(bitmap, format, transfer, positionMs, latencyNs); SystemClock.elapsedRealtimeNanos() } else 0L
        val m = correction
        if (format == CaptureFormat.F16_EXTENDED_SRGB) {
            readHalves()
            transfer.toSrgb(floats, width * height, m, pixels, exactTransfer)
        } else if (m != null) {
            bitmap.getPixels(pixels, 0, width, 0, 0, width, height)
            val f = floats
            for (i in pixels.indices) {
                val px = pixels[i]
                f[3 * i] = (px shr 16 and 0xff) * INV255; f[3 * i + 1] = (px shr 8 and 0xff) * INV255; f[3 * i + 2] = (px and 0xff) * INV255
            }
            transfer.toSrgb(f, width * height, m, pixels, exactTransfer)
        } else {
            // argb8888 uncorrected (production before 2.12.2026): 8-bit sRGB ints, the 8-bit transfer tables
            bitmap.getPixels(pixels, 0, width, 0, 0, width, height)
            transfer.toSrgb(pixels)
        }
        val edges = colors.compute(pixels, width, height, SystemClock.uptimeMillis())
        p?.evaluated(SystemClock.elapsedRealtimeNanos() - e0)
        used++
        last = edges
        onFrame(Frame(edges, positionMs, pixels, width, height))
    }

    /**
     * The F16 copy's raw halves (R, G, B, A per pixel) into [floats] as r, g, b. `copyPixelsToBuffer` copies the
     * bitmap's memory unchanged; `getPixels` would convert to 8-bit sRGB ints, clipping negatives and values above 1.
     */
    private fun readHalves() {
        val view = halfView // before the copy moves the byte buffer's position
        halfBytes.rewind()
        bitmap.copyPixelsToBuffer(halfBytes)
        view.rewind()
        view.get(halves)
        val f = floats; val h = halves
        for (p in 0 until width * height) {
            f[3 * p] = Half.toFloat(h[4 * p].toInt()); f[3 * p + 1] = Half.toFloat(h[4 * p + 1].toInt()); f[3 * p + 2] = Half.toFloat(h[4 * p + 2].toInt())
        }
    }

    fun start() {
        probe?.let { p -> handler.post { p.started(thread.threadId) } }
        handler.post(tick)
    }

    fun release() {
        open = false
        handler.removeCallbacksAndMessages(null)
        thread.quitSafely()
    }

    /** One line for the log; the counters start again. */
    fun stats(): String {
        val e = last
        val line = "copies $used used, $failed failed, slowest ${slowestUs / 1000} ms, $transfer, open $open" +
            (e?.let { ", bars t${it.bars.top} b${it.bars.bottom} l${it.bars.left} r${it.bars.right}" +
                (it.left.firstOrNull()?.let { c -> ", l0 ${c.joinToString(",")}" } ?: "") +
                (it.right.lastOrNull()?.let { c -> ", r-top ${c.joinToString(",")}" } ?: "") } ?: "")
        used = 0; failed = 0; slowestUs = 0
        return line
    }

    private companion object { const val INV255 = 1f / 255 }

    /** Media position = [positionMs] at [atMs] (uptime) plus the time since, times [speed]; [speed] 0 while paused. */
    class PositionClock(private val positionMs: Long, private val atMs: Long, private val speed: Float) {
        fun now(): Long = positionMs + ((SystemClock.uptimeMillis() - atMs) * speed).toLong()
    }
}

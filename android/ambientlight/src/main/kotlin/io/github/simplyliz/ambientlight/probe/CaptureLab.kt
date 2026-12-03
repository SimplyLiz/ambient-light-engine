package io.github.simplyliz.ambientlight.probe

import io.github.simplyliz.ambientlight.CaptureFormat
import io.github.simplyliz.ambientlight.CaptureProbe
import io.github.simplyliz.ambientlight.Transfer
import android.graphics.Bitmap
import android.os.Build
import android.os.SystemClock
import android.util.Log
import android.view.PixelCopy
import java.io.File
import java.nio.ByteBuffer
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * Measures a [io.github.simplyliz.ambientlight.AmbientLight]'s capture per window: PixelCopy latency,
 * copies used and failed, the evaluation's cost, the capture thread's CPU time, and dumps every [dumpEvery]th raw copy
 * into [dumpDir] (0: none). Only for measuring; hand it as [io.github.simplyliz.ambientlight.AmbientLight.Config.probe].
 */
class CaptureLab(
    private val dumpDir: File? = null,
    private val dumpEvery: Int = 0,
    /** Written into `run.json`, e.g. the clip and the lab settings; asked at the first dumped frame. */
    private val labels: () -> Map<String, Any?> = { emptyMap() },
) : CaptureProbe {
    private val latency = Percentiles()
    private val cost = Percentiles()
    private val failed = AtomicInteger()
    private val lastError = AtomicInteger()
    private val copies = AtomicLong()
    @Volatile private var threadId = 0
    @Volatile private var bitmapLabel: String? = null
    @Volatile private var colorSpace: String? = null
    @Volatile private var correction: String? = null
    private var cpuTicksBefore = -1L
    private var dumped = 0
    @Volatile private var dumpBusy = false
    private val writer = if (dumpDir != null && dumpEvery > 0) Executors.newSingleThreadExecutor { Thread(it, "ambientlight-dump") } else null

    override fun started(threadId: Int) { this.threadId = threadId }

    override fun copied(result: Int, latencyNs: Long) {
        if (result != CaptureProbe.REJECTED) latency.add(latencyNs / 1000)
        if (result != PixelCopy.SUCCESS) { failed.incrementAndGet(); lastError.set(result) }
    }

    override fun frame(bitmap: Bitmap, format: CaptureFormat, transfer: Transfer, positionMs: Long?, latencyNs: Long) {
        val n = copies.getAndIncrement()
        if (bitmapLabel == null) {
            bitmapLabel = format.id
            colorSpace = if (Build.VERSION.SDK_INT >= 26) bitmap.colorSpace?.name else null
        }
        val w = writer ?: return
        if (n % dumpEvery != 0L || dumpBusy) return
        val raw = ByteArray(bitmap.byteCount)
        bitmap.copyPixelsToBuffer(ByteBuffer.wrap(raw))
        val index = dumped++
        val width = bitmap.width; val height = bitmap.height
        val space = colorSpace
        val uptime = SystemClock.uptimeMillis()
        dumpBusy = true
        w.execute {
            try {
                val dir = dumpDir!!
                if (index == 0) {
                    dir.mkdirs()
                    File(dir, "run.json").writeText(DumpFormat.runJson(dir.name, width, height, format.id,
                        if (format.f16) "rgba16f-le" else "png-rgba8", space, transfer.name, dumpEvery, labels() + ("correction" to correction)))
                }
                val name = DumpFormat.name(index)
                val file = if (format.f16) "$name.rgba16f" else "$name.png"
                File(dir, file).writeBytes(if (format.f16) raw else DumpFormat.png(raw, width, height))
                File(dir, "$name.json").writeText(DumpFormat.frameJson(index, n, file, width, height, format.id, space,
                    transfer.name, positionMs, uptime, latencyNs / 1000))
            } catch (e: Exception) {
                Log.w(TAG, "dump failed: $e")
            } finally {
                dumpBusy = false
            }
        }
    }

    override fun corrected(description: String) { correction = description }

    override fun evaluated(costNs: Long) { cost.add(costNs / 1000) }

    /** The window since the last call, as fields of the lab line; the counters start again. */
    fun window(): Map<String, Any?> {
        val l = latency.take(50, 95, 99)
        val c = cost.take(50, 95)
        val f = failed.getAndSet(0)
        val ticks = threadTicks()
        val cpuMs = if (ticks >= 0 && cpuTicksBefore >= 0) (ticks - cpuTicksBefore) * 10 else null
        if (ticks >= 0) cpuTicksBefore = ticks
        return linkedMapOf(
            "bitmap" to bitmapLabel, "colorSpace" to colorSpace, "correction" to correction,
            "copies" to l.count, "used" to c.count, "failed" to f, "lastError" to lastError.get().takeIf { f > 0 },
            "copyUs" to listOf(l.values[0], l.values[1], l.values[2], l.max),
            "evalUs" to listOf(c.values[0], c.values[1], c.max),
            "captureCpuMs" to cpuMs, "dumped" to dumped,
        )
    }

    fun release() { writer?.shutdown() }

    /** utime + stime of the capture thread in clock ticks (USER_HZ 100 on Android), -1 if unknown. */
    private fun threadTicks(): Long {
        val tid = threadId.takeIf { it > 0 } ?: return -1
        return runCatching {
            val f = File("/proc/self/task/$tid/stat").readText().substringAfterLast(')').trim().split(' ')
            f[11].toLong() + f[12].toLong() // fields 14 and 15 of stat(5); after the name, field 3 is index 0
        }.getOrDefault(-1)
    }

    companion object { const val TAG = "AmbientLightLab" }
}

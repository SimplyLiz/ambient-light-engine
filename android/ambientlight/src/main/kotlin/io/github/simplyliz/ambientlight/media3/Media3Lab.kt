package io.github.simplyliz.ambientlight.media3

import io.github.simplyliz.ambientlight.probe.CaptureLab
import io.github.simplyliz.ambientlight.probe.Json
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import android.util.Log
import androidx.annotation.OptIn
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.DecoderCounters
import androidx.media3.exoplayer.ExoPlayer

/**
 * The lab's measuring window: every [windowMs] one line on logcat
 * `AmbientLightLab`, a JSON object with the video's dropped and skipped frames (Media3's decoder counters), its format,
 * the app process's CPU time, the [capture]'s figures (null while Ambient Light is off: the baseline) and [labels].
 * Only for measuring; main thread.
 */
@OptIn(markerClass = [UnstableApi::class])
class Media3Lab(
    private val player: ExoPlayer,
    private val capture: () -> CaptureLab?,
    private val labels: Map<String, Any?>,
    private val windowMs: Long = 10_000,
) {
    private val main = Handler(Looper.getMainLooper())
    private var window = 0
    // the decoder's counters start at 0 with each decoder; window 0 (startup) counts from there
    private var counters: DecoderCounters? = null
    private var rendered = 0; private var dropped = 0; private var skipped = 0
    private var cpuMs = Process.getElapsedCpuTime()
    private var wallMs = SystemClock.elapsedRealtime()

    private val tick = object : Runnable {
        override fun run() { log(); main.postDelayed(this, windowMs) }
    }

    init { main.postDelayed(tick, windowMs) }

    fun release() { main.removeCallbacks(tick) }

    private fun log() {
        val line = linkedMapOf<String, Any?>("window" to window++)
        line.putAll(labels)
        val now = SystemClock.elapsedRealtime(); val cpu = Process.getElapsedCpuTime()
        line["wallMs"] = now - wallMs
        line["cpuMs"] = cpu - cpuMs
        wallMs = now; cpuMs = cpu
        line["playing"] = player.isPlaying
        line["positionMs"] = player.currentPosition
        player.videoFormat?.let { f ->
            line["video"] = linkedMapOf("w" to f.width, "h" to f.height, "mime" to f.sampleMimeType, "codecs" to f.codecs,
                "fps" to f.frameRate, "transfer" to f.colorInfo?.colorTransfer, "space" to f.colorInfo?.colorSpace,
                "range" to f.colorInfo?.colorRange)
        }
        player.videoDecoderCounters?.let { c ->
            c.ensureUpdated()
            if (c !== counters) { counters = c; rendered = 0; dropped = 0; skipped = 0 } // a new decoder (format change)
            line["rendered"] = c.renderedOutputBufferCount - rendered
            line["dropped"] = c.droppedBufferCount - dropped
            line["skipped"] = c.skippedOutputBufferCount - skipped
            line["maxConsecutiveDropped"] = c.maxConsecutiveDroppedBufferCount
            rendered = c.renderedOutputBufferCount; dropped = c.droppedBufferCount; skipped = c.skippedOutputBufferCount
        }
        line["capture"] = capture()?.window()
        Log.i(CaptureLab.TAG, Json.write(line))
    }
}

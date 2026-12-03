package io.github.simplyliz.ambientlight

import android.graphics.Bitmap

/**
 * Looks over [Capture]'s shoulder, for measuring (`io.github.simplyliz.ambientlight.probe.CaptureLab`). Everything is called on the capture
 * thread; nothing may block long or keep [Bitmap]s. Without a probe the capture does nothing of this.
 */
interface CaptureProbe {
    /** The capture thread runs; [threadId] is its Linux thread id (for its CPU time). */
    fun started(threadId: Int) {}

    /** A copy came back with PixelCopy's [result] after [latencyNs]; [REJECTED]: the request itself threw. */
    fun copied(result: Int, latencyNs: Long) {}

    /** A copy that counts, before [Transfer]: the raw pixels as PixelCopy wrote them. */
    fun frame(bitmap: Bitmap, format: CaptureFormat, transfer: Transfer, positionMs: Long?, latencyNs: Long) {}

    /** The video's colour format and the YCbCr correction in use changed; [description] as `video=… range=… decoder=… matrix=…`. */
    fun corrected(description: String) {}

    /** What reading the pixels, [Transfer] and [EdgeColors] took for that copy. */
    fun evaluated(costNs: Long) {}

    companion object {
        /** [copied]'s result when PixelCopy.request threw (no surface, or a bitmap it does not take). */
        const val REJECTED = -1
    }
}

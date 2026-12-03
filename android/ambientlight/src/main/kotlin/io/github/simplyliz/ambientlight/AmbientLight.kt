package io.github.simplyliz.ambientlight

import io.github.simplyliz.ambientlight.field.LinearMean
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.view.SurfaceView

/**
 * Ambient light for one video (docs/spec/alp-v1.md): copies the picture from a SurfaceView, computes the edge colours and
 * sends them as ALP datagrams to a light engine. Knows no player: the app reports what its player does (or uses
 * [io.github.simplyliz.ambientlight.media3.Media3AmbientLight]). Main thread only.
 *
 * Frames go out only while [playing] and while the surface shows the current position: [seeked] closes the gate until
 * [frameRendered] (copies already in flight are dropped), so no colour of the old picture follows a seek. Not
 * playing sends one stop. Off ([enabled] false or no surface attached), nothing of it runs: no thread, no copy,
 * no socket.
 */
class AmbientLight(private val config: Config) {
    /**
     * [sinks]: where the light goes, any number at once ([SinkConfig.Alp]). [source]: this
     * sender's id (ALP `src`), so a receiver can tell senders apart; any stable string, e.g. the
     * app's package name. [layout]: fields per edge. [hz]: frames per second.
     * [captureWidth]×[captureHeight]: the copy the colours are computed from. [captureFormat] and [probe]: for
     * measuring (`io.github.simplyliz.ambientlight.probe`); the defaults are the normal client, with no probe nothing extra runs.
     * Defaults since the A/B at the lamps (2.12.2026): 128×72, `f16-ext`, matrix correction,
     * algorithm B. The old client: 64×36, [CaptureFormat.ARGB_8888], no correction, [FieldReducer.SRGB_MEAN].
     */
    data class Config(
        val source: String,
        val sinks: List<SinkConfig>,
        val layout: Layout = Layout(),
        val hz: Int = 10,
        val captureWidth: Int = 128,
        val captureHeight: Int = 72,
        val captureFormat: CaptureFormat = CaptureFormat.F16_EXTENDED_SRGB,
        val probe: CaptureProbe? = null,
        /** Makes the field reducer (one per capture); production: the linear mean (algorithm B), before 2.12.2026 A. */
        val reducer: () -> FieldReducer = { LinearMean() },
        /**
         * Undo the copy path's wrong YCbCr matrix (E1b, [ColorCorrection]); only where measured (device and bitmap),
         * only for a known video matrix in limited range. Off: the 8-bit path exactly as before.
         */
        val matrixCorrection: Boolean = true,
        /** The float path decodes PQ/HLG by formula instead of the interpolated table (lab: cost and accuracy). */
        val exactTransfer: Boolean = false,
    ) {
        init {
            require(sinks.isNotEmpty()) { "at least one sink" }
            require(hz in 2..30) { "hz in 2..30 (ALP: a receiver times out after 1 s)" }
        }
    }

    private val main = Handler(Looper.getMainLooper())
    private var view: SurfaceView? = null
    private var sinks: List<Sink> = emptyList()
    private var capture: Capture? = null
    private var playing = false
    /** The surface shows a frame of the current position (false from a seek until its first frame). */
    private var pictureCurrent = true
    private var seeks = 0
    private var positionMs: Long? = null
    private var positionAt = 0L
    private var speed = 1f
    private var transfer = Transfer.SDR
    private var matrix: YCbCrMatrix? = null
    private var range = ColorRange.UNKNOWN
    private var described: String? = null

    var enabled = false
        set(value) { field = value; rebuild() }

    fun attach(surface: SurfaceView) { view = surface; rebuild() }
    fun detach(surface: SurfaceView) { if (view === surface) { view = null; rebuild() } }

    /** The video plays (not paused, not buffering, not ended, no error). */
    fun playing(isPlaying: Boolean) { playing = isPlaying; update() }

    /** Where the video is now, in ms of the media, and how fast it runs; null for a source without positions (live). */
    fun position(ms: Long?, speed: Float = 1f) {
        positionMs = ms; positionAt = SystemClock.uptimeMillis(); this.speed = speed
        update()
    }

    /** The video's transfer curve (SDR, PQ for HDR10, HLG), so HDR comes out as sRGB. */
    fun transfer(t: Transfer) { transfer = t; update() }

    /** The video's colour format: transfer curve, YCbCr [matrix] (null: not signalled) and [range]. */
    fun colorFormat(t: Transfer, matrix: YCbCrMatrix?, range: ColorRange) {
        transfer = t; this.matrix = matrix; this.range = range
        update()
    }

    /** A seek: no colours until [frameRendered] (or [SEEK_FALLBACK_MS], should it not come). */
    fun seeked() {
        pictureCurrent = false
        capture?.let { it.generation++ }
        update()
        debug { "seek: gate closed until its first frame" }
        val seek = ++seeks
        main.postDelayed({
            if (seek == seeks && !pictureCurrent) { debug { "no first frame after the seek, gate opens anyway" }; frameRendered() }
        }, SEEK_FALLBACK_MS)
    }

    /** The first frame since the surface was set or since a seek is on the screen. */
    fun frameRendered() {
        if (!pictureCurrent) debug { "first frame rendered" }
        pictureCurrent = true
        update()
    }

    fun release() {
        enabled = false
        main.removeCallbacksAndMessages(null)
    }

    private fun rebuild() {
        val v = view
        if (enabled && v != null && capture == null) {
            val made = config.sinks.map { sink(it) }
            sinks = made
            capture = Capture(v, config.captureWidth, config.captureHeight, 1000L / config.hz, config.layout,
                config.captureFormat, config.probe, config.reducer(), config.exactTransfer) { f -> made.forEach { it.frame(f) } }.also { it.start() }
            described = null
            update()
            main.postDelayed(stats, 10_000)
        } else if ((!enabled || v == null) && capture != null) {
            main.removeCallbacks(stats)
            capture?.release(); capture = null
            sinks.forEach { it.release() }; sinks = emptyList()
        }
    }

    private fun sink(c: SinkConfig): Sink = when (c) {
        is SinkConfig.Alp -> Sender(c.host, c.port, config.source, config.hz)
    }

    private fun update() {
        val c = capture ?: return
        c.transfer = transfer
        val decoder = if (config.matrixCorrection) ColorCorrection.correctionDecoder(Build.HARDWARE, c.formatId) else null
        val m = ColorCorrection.matrix(decoder, matrix, range)
        c.correction = m
        val d = "video=${matrix ?: "unset"} range=$range transfer=$transfer decoder=${decoder ?: "untouched"} matrix=${ColorCorrection.describe(m)}"
        if (d != described) { described = d; config.probe?.corrected(d); debug { "colour: $d" } }
        c.clock = positionMs?.let { Capture.PositionClock(it, positionAt, if (playing) speed else 0f) }
        val open = playing && pictureCurrent
        if (open != c.open) debug { "gate ${if (open) "open" else "closed"}: playing $playing, picture current $pictureCurrent" }
        c.open = open
        sinks.forEach { it.active = open }
    }

    private val stats = object : Runnable {
        override fun run() {
            debug { capture?.stats() ?: "" }
            main.postDelayed(this, 10_000)
        }
    }

    private inline fun debug(message: () -> String) {
        if (Log.isLoggable(TAG, Log.DEBUG)) Log.d(TAG, message())
    }

    companion object {
        /** Logcat tag; diagnostics with `adb shell setprop log.tag.AmbientLight DEBUG`. */
        const val TAG = "AmbientLight"
        const val SEEK_FALLBACK_MS = 2_000L
    }
}

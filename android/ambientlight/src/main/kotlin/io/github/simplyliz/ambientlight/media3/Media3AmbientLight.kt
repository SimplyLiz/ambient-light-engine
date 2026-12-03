package io.github.simplyliz.ambientlight.media3

import io.github.simplyliz.ambientlight.AmbientLight
import io.github.simplyliz.ambientlight.ColorRange
import io.github.simplyliz.ambientlight.Transfer
import io.github.simplyliz.ambientlight.YCbCrMatrix
import android.os.Handler
import android.os.Looper
import androidx.media3.common.C
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.exoplayer.ExoPlayer

/**
 * Feeds an [AmbientLight] from a Media3 [ExoPlayer]: playing, position, speed, seeks, first frames and the video's
 * transfer curve. Needs `androidx.media3:media3-exoplayer` in the app; the library itself only compiles against it.
 *
 *     val light = AmbientLight(AmbientLight.Config(source = packageName, sinks = listOf(SinkConfig.Alp("192.0.2.10"))))
 *     val binding = Media3AmbientLight(player, light)
 *     light.attach(playerView.videoSurfaceView as SurfaceView)
 *     light.enabled = true
 *     …
 *     binding.release(); light.release()
 *
 * Create it right after the player, before the first frame: it counts that frame as the start of the picture.
 */
class Media3AmbientLight(private val player: ExoPlayer, private val light: AmbientLight) : Player.Listener {
    private val main = Handler(Looper.getMainLooper())

    /** Media positions drift from the clock (buffering, speed changes); once a second they are taken again. */
    private val resync = object : Runnable {
        override fun run() { sync(); main.postDelayed(this, 1_000) }
    }

    init {
        player.addListener(this)
        sync()
        main.postDelayed(resync, 1_000)
    }

    fun release() {
        main.removeCallbacks(resync)
        player.removeListener(this)
    }

    private fun sync() {
        val info = player.videoFormat?.colorInfo
        light.colorFormat(transferOf(info?.colorTransfer), matrixOf(info?.colorSpace), rangeOf(info?.colorRange))
        val live = player.isCurrentMediaItemLive && !player.isCurrentMediaItemSeekable
        light.position(if (live) null else player.currentPosition, player.playbackParameters.speed)
        light.playing(player.isPlaying)
    }

    override fun onIsPlayingChanged(isPlaying: Boolean) = sync()
    override fun onPlaybackParametersChanged(playbackParameters: PlaybackParameters) = sync()
    override fun onVideoSizeChanged(videoSize: VideoSize) = sync()
    override fun onRenderedFirstFrame() = light.frameRendered()

    override fun onPositionDiscontinuity(oldPosition: Player.PositionInfo, newPosition: Player.PositionInfo, reason: Int) {
        if (reason == Player.DISCONTINUITY_REASON_SEEK || reason == Player.DISCONTINUITY_REASON_SEEK_ADJUSTMENT) light.seeked()
        sync()
    }

    companion object {
        fun transferOf(colorTransfer: Int?): Transfer = when (colorTransfer) {
            C.COLOR_TRANSFER_ST2084 -> Transfer.PQ
            C.COLOR_TRANSFER_HLG -> Transfer.HLG
            else -> Transfer.SDR
        }

        /** Media3's colour space is matrix and primaries in one; here only the YCbCr matrix counts. Unset: null. */
        fun matrixOf(colorSpace: Int?): YCbCrMatrix? = when (colorSpace) {
            C.COLOR_SPACE_BT601 -> YCbCrMatrix.BT601
            C.COLOR_SPACE_BT709 -> YCbCrMatrix.BT709
            C.COLOR_SPACE_BT2020 -> YCbCrMatrix.BT2020
            else -> null
        }

        fun rangeOf(colorRange: Int?): ColorRange = when (colorRange) {
            C.COLOR_RANGE_LIMITED -> ColorRange.LIMITED
            C.COLOR_RANGE_FULL -> ColorRange.FULL
            else -> ColorRange.UNKNOWN
        }
    }
}

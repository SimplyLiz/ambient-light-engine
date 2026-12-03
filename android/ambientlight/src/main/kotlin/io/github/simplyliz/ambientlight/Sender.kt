package io.github.simplyliz.ambientlight

import android.os.SystemClock
import android.util.Log
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Fire and forget to the light engine: one ALP datagram per frame, a stop when the picture stops. Own thread:
 * neither the capture nor the main thread resolves or sends. Errors are only logged; after one the sender waits
 * [RETRY_MS] before it tries again, so a missing engine costs nothing but a log line now and then.
 */
internal class Sender(private val host: String, private val port: Int, private val source: String, private val hz: Int) : Sink {
    private val executor = Executors.newSingleThreadExecutor { Thread(it, "ambientlight-udp").apply { isDaemon = true } }
    private var socket: DatagramSocket? = null
    private var address: InetAddress? = null
    private var seq = 0
    private var retryAt = 0L
    /** A frame is in flight; the next one is dropped instead of piling up behind a slow resolve. */
    private val busy = AtomicBoolean(false)
    /** Something was sent since the last stop: a stop goes out once, not on every pause after it. */
    private var live = false

    /** False sends the stop, and frames that were already on their way stay dark. */
    @Volatile override var active = false
        set(value) {
            val was = field
            field = value
            if (was && !value) executor.execute { if (live) { live = false; datagram(Protocol.stop(source, ++seq, SystemClock.uptimeMillis())) } }
        }

    override fun frame(frame: Frame) {
        val edges = frame.edges; val positionMs = frame.positionMs
        if (!active || !busy.compareAndSet(false, true)) return
        executor.execute {
            try {
                // a stop may have come while this waited: no frame after the stop
                if (!active || SystemClock.uptimeMillis() < retryAt) return@execute
                if (datagram(Protocol.frame(source, ++seq, SystemClock.uptimeMillis(), hz, positionMs, edges))) live = true
            } finally { busy.set(false) }
        }
    }

    override fun release() {
        active = false
        executor.execute { socket?.close(); socket = null }
        executor.shutdown()
    }

    private fun datagram(text: String): Boolean = try {
        val s = socket ?: DatagramSocket().also { socket = it }
        val a = address ?: InetAddress.getByName(host).also { address = it }
        val bytes = text.toByteArray()
        s.send(DatagramPacket(bytes, bytes.size, a, port))
        true
    } catch (e: Exception) {
        // the engine's address may change with the router's lease: look it up again next time
        address = null
        retryAt = SystemClock.uptimeMillis() + RETRY_MS
        Log.w(AmbientLight.TAG, "send to $host:$port failed: $e")
        false
    }

    companion object { const val RETRY_MS = 5_000L }
}

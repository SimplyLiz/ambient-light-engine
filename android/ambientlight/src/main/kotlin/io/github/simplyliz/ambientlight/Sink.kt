package io.github.simplyliz.ambientlight

/**
 * What one capture produced, handed to every sink. [pixels] (ARGB ints, [width]×[height], sRGB after the HDR decode)
 * belongs to the capture and is overwritten by the next one: a sink reads it during [Sink.frame] or copies what it
 * needs, never keeps it.
 */
internal class Frame(val edges: Edges, val positionMs: Long?, val pixels: IntArray, val width: Int, val height: Int)

/**
 * One output of the ambient light. Sinks run side by side from the same capture; each has its own thread for the
 * network, so a slow or missing receiver costs the others nothing. [active] true: frames flow; the change to false
 * is the stop (ALP: a stop datagram).
 */
internal interface Sink {
    var active: Boolean
    /** Called on the capture thread; must return fast. */
    fun frame(frame: Frame)
    fun release()
}

/** Where the ambient light goes; [AmbientLight.Config.sinks] lists any number of them. */
sealed interface SinkConfig {
    /** ALP v1 over UDP to a light engine (docs/spec/alp-v1.md): the edge colours. */
    data class Alp(val host: String, val port: Int = Protocol.PORT) : SinkConfig
}

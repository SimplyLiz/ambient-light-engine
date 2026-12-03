package io.github.simplyliz.ambientlight.field

import io.github.simplyliz.ambientlight.FieldReducer

/** The field reducers by letter. Each call makes a fresh reducer. */
object Algorithms {
    val all: Map<String, Pair<String, () -> FieldReducer>> = linkedMapOf(
        "A" to ("sRGB mean (until 2.12.2026)" to { FieldReducer.SRGB_MEAN }),
        "B" to ("linear mean (production)" to { LinearMean() }),
        "C" to ("edge-weighted linear" to { EdgeWeighted() }),
        "D" to ("dominant (histogram)" to { Dominant() }),
        "E" to ("hybrid mean/dominant" to { Hybrid() }),
        "F" to ("luma + Oklab chroma" to { LumaChroma() }),
    )

    fun parse(list: String): List<String> = list.split(',').map { it.trim().uppercase() }.filter { it.isNotEmpty() }.onEach {
        require(it in all) { "unknown algorithm $it (known: ${all.keys.joinToString(",")})" }
    }
}

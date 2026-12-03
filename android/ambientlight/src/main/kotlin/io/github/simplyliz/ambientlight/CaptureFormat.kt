package io.github.simplyliz.ambientlight

import android.graphics.Bitmap
import android.graphics.ColorSpace
import android.os.Build

/**
 * The bitmap PixelCopy copies into. [ARGB_8888] (sRGB) is what the client uses; the others are for measuring what
 * PixelCopy delivers with a wider target: does it tone-map HDR then, or hand over
 * a wider range? Colour spaces need API 26; below, and where a combination is refused, [create] gives [ARGB_8888].
 */
enum class CaptureFormat(val id: String) {
    ARGB_8888("argb8888"),
    ARGB_8888_BT2020("argb8888-bt2020"),
    F16_EXTENDED_SRGB("f16-ext"),
    F16_LINEAR_EXTENDED_SRGB("f16-linear"),
    F16_BT2020("f16-bt2020");

    val f16: Boolean get() = name.startsWith("F16")

    /** The bitmap, and the format it really has (the requested one, or [ARGB_8888] where that was refused). */
    fun create(width: Int, height: Int): Pair<Bitmap, CaptureFormat> {
        if (this == ARGB_8888 || Build.VERSION.SDK_INT < 26) return Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888) to ARGB_8888
        return runCatching {
            val space = ColorSpace.get(when (this) {
                ARGB_8888_BT2020, F16_BT2020 -> ColorSpace.Named.BT2020
                F16_EXTENDED_SRGB -> ColorSpace.Named.EXTENDED_SRGB
                else -> ColorSpace.Named.LINEAR_EXTENDED_SRGB
            })
            Bitmap.createBitmap(width, height, if (f16) Bitmap.Config.RGBA_F16 else Bitmap.Config.ARGB_8888, true, space) to this
        }.getOrElse { ARGB_8888.create(width, height) }
    }

    companion object {
        fun of(id: String?): CaptureFormat = entries.firstOrNull { it.id == id } ?: ARGB_8888
    }
}

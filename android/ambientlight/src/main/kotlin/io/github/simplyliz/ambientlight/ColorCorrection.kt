package io.github.simplyliz.ambientlight

/**
 * The YCbCr matrix of a video (luma coefficients Kr, Kb), as in BT.601, BT.709 and BT.2020 (non-constant luminance).
 * Only the matrix: primaries and transfer curve are separate questions ([Transfer]).
 */
enum class YCbCrMatrix(val kr: Double, val kb: Double) {
    BT601(0.299, 0.114),
    BT709(0.2126, 0.0722),
    BT2020(0.2627, 0.0593);

    /** Non-linear R'G'B' (0..1) → Y' (0..1), Cb, Cr (−0.5..0.5), row-major 3×3. Full range: no offsets, no scaling. */
    fun encode(): DoubleArray {
        val kg = 1 - kr - kb
        return doubleArrayOf(
            kr, kg, kb,
            -kr / (2 * (1 - kb)), -kg / (2 * (1 - kb)), 0.5,
            0.5, -kg / (2 * (1 - kr)), -kb / (2 * (1 - kr)),
        )
    }

    /** Y'CbCr → R'G'B', the inverse of [encode]. */
    fun decode(): DoubleArray {
        val kg = 1 - kr - kb
        return doubleArrayOf(
            1.0, 0.0, 2 * (1 - kr),
            1.0, -2 * (1 - kb) * kb / kg, -2 * (1 - kr) * kr / kg,
            1.0, 2 * (1 - kb), 0.0,
        )
    }
}

/** The quantisation range of a video's YCbCr: limited (16–235 in 8 bit) or full (0–255); [UNKNOWN] when unsignalled. */
enum class ColorRange { LIMITED, FULL, UNKNOWN }

/**
 * What a capture path does to YCbCr, and the 3×3 that undoes it.
 *
 * Measured on the Bravia (MT5895): PixelCopy turns the video's YCbCr into RGB with BT.601 coefficients whatever the
 * video's matrix is; the result is the video's R'G'B' seen through the wrong matrix. Re-encoding that with BT.601 and
 * decoding with the video's matrix gives the right R'G'B' back: one fixed matrix `decode(video) · encode(601)`, applied
 * to non-linear code values before any transfer curve.
 *
 * Range: the limited-range offsets and scales are the same on the way in and out, so they cancel in that product,
 * provided the copy path expanded the range correctly. On the Bravia it does for limited range (greys arrive exact,
 * 0 and 1.0 at the 10-bit codes 64 and 940); full-range sources are unmeasured, so they get no correction.
 * Primaries are untouched here (the matrix is not a gamut conversion); [Transfer] does BT.2020 → BT.709 for HDR.
 */
object ColorCorrection {
    /** The device's copy path decodes YCbCr with this matrix; null where nothing is known (no correction there). */
    fun captureDecodes(hardware: String?, formatId: String): YCbCrMatrix? =
        if (hardware in BT601_DECODERS && formatId in AFFECTED_FORMATS) YCbCrMatrix.BT601 else null

    /** `Build.HARDWARE` of devices measured to decode with BT.601. */
    val BT601_DECODERS = setOf("mt5895")

    /** [CaptureFormat] ids of the copies measured there. The other bitmaps re-convert as if sRGB and are unusable anyway. */
    val AFFECTED_FORMATS = setOf("argb8888", "f16-ext")

    /**
     * The decoder to correct for on this copy, or null for no correction. Only `f16-ext`: an 8-bit copy has already
     * clipped what the wrong matrix pushed past 0..1, and the correction then makes saturated colours worse (pure
     * BT.709 green 1.17 → 1.0 → 0.85), so `argb8888` stays uncorrected even though it decodes with BT.601 as well.
     */
    fun correctionDecoder(hardware: String?, formatId: String): YCbCrMatrix? =
        if (formatId in CORRECTED_FORMATS) captureDecodes(hardware, formatId) else null

    /** [CaptureFormat] ids the correction runs on (decision 1.12.2026). */
    val CORRECTED_FORMATS = setOf("f16-ext")

    /**
     * The 3×3 (row-major, floats) that turns R'G'B' decoded with [decodedWith] into R'G'B' decoded with [video], or
     * null for no correction: unknown matrix, unknown decoder, full range, or the two agree (identity).
     */
    fun matrix(decodedWith: YCbCrMatrix?, video: YCbCrMatrix?, range: ColorRange): FloatArray? {
        if (decodedWith == null || video == null || video == decodedWith || range == ColorRange.FULL) return null
        val m = multiply(video.decode(), decodedWith.encode())
        return FloatArray(9) { m[it].toFloat() }
    }

    /** a · b, both row-major 3×3. */
    fun multiply(a: DoubleArray, b: DoubleArray): DoubleArray = DoubleArray(9) { i ->
        val r = i / 3; val c = i % 3
        a[r * 3] * b[c] + a[r * 3 + 1] * b[3 + c] + a[r * 3 + 2] * b[6 + c]
    }

    /** [m] (row-major 3×3) applied to the triple at [rgb][[i]] in place. */
    fun apply(m: FloatArray, rgb: FloatArray, i: Int) {
        val r = rgb[i]; val g = rgb[i + 1]; val b = rgb[i + 2]
        rgb[i] = m[0] * r + m[1] * g + m[2] * b
        rgb[i + 1] = m[3] * r + m[4] * g + m[5] * b
        rgb[i + 2] = m[6] * r + m[7] * g + m[8] * b
    }

    /** One line for logs: the matrix's diagonal, or "off". */
    fun describe(m: FloatArray?): String = m?.let { String.format(java.util.Locale.ROOT, "diag %.3f %.3f %.3f", it[0], it[4], it[8]) } ?: "off"
}

/** IEEE 754 half precision → float, for reading an RGBA_F16 copy without Android's `Half` (JVM-testable). */
object Half {
    fun toFloat(h: Int): Float {
        val bits = h and 0xffff
        val sign = (bits and 0x8000) shl 16
        val exp = bits shr 10 and 0x1f
        val mant = bits and 0x3ff
        return when (exp) {
            0 -> (if (sign != 0) -1f else 1f) * mant * SUBNORMAL // ±0 and subnormals
            0x1f -> Float.fromBits(sign or 0x7f800000 or (mant shl 13)) // inf, NaN
            else -> Float.fromBits(sign or ((exp + 112) shl 23) or (mant shl 13))
        }
    }

    /** 2^-24, the step of half's subnormals. */
    private const val SUBNORMAL = 5.9604645E-8f
}

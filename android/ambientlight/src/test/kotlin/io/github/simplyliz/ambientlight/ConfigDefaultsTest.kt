package io.github.simplyliz.ambientlight

import io.github.simplyliz.ambientlight.field.LinearMean
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The client's defaults since the A/B at the lamps (2.12.2026). */
class ConfigDefaultsTest {
    @Test fun `128x72, f16-ext, matrix on, algorithm B`() {
        val c = AmbientLight.Config(source = "s", sinks = listOf(SinkConfig.Alp("h")))
        assertEquals(128 to 72, c.captureWidth to c.captureHeight)
        assertEquals(CaptureFormat.F16_EXTENDED_SRGB, c.captureFormat)
        assertTrue(c.matrixCorrection)
        assertTrue(c.reducer() is LinearMean)
    }
}

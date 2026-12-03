package io.github.simplyliz.ambientlight.probe

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PercentilesTest {
    @Test fun `nearest rank over one window, then empty`() {
        val p = Percentiles(capacity = 200)
        for (v in 100 downTo 1) p.add(v.toLong())
        val w = p.take(50, 95, 99, 100)
        assertEquals(100L, w.count)
        assertEquals(listOf(50L, 95L, 99L, 100L), w.values)
        assertEquals(100L, w.max)
        val empty = p.take(50)
        assertEquals(0L, empty.count)
        assertNull(empty.values[0])
        assertNull(empty.max)
    }

    @Test fun `a full buffer keeps the newest samples and counts all`() {
        val p = Percentiles(capacity = 10)
        for (v in 1..25) p.add(v.toLong())
        val w = p.take(0, 100)
        assertEquals(25L, w.count)
        assertEquals(listOf(16L, 25L), w.values)
    }

    @Test fun `one sample is every percentile`() {
        val p = Percentiles()
        p.add(7)
        assertEquals(listOf(7L, 7L, 7L), p.take(50, 95, 99).values)
    }
}

package io.github.simplyliz.ambientlight.probe

/**
 * Samples of one measuring window, for percentiles. Fixed capacity, [add] allocates nothing; once full, the oldest
 * sample is overwritten (the window then counts the last [capacity]). [add] and [take] may run on different threads.
 */
class Percentiles(val capacity: Int = 512) {
    private val samples = LongArray(capacity)
    private val sorted = LongArray(capacity)
    private var next = 0
    private var size = 0
    private var total = 0L

    @Synchronized fun add(value: Long) {
        samples[next] = value
        next = (next + 1) % capacity
        if (size < capacity) size++
        total++
    }

    /**
     * The window's percentiles of [ps] (0..100, nearest rank) and how many samples it saw; then it starts empty.
     * Each percentile is null without samples.
     */
    @Synchronized fun take(vararg ps: Int): Window {
        val n = size
        System.arraycopy(samples, 0, sorted, 0, n)
        java.util.Arrays.sort(sorted, 0, n)
        val values = ps.map { p -> if (n == 0) null else sorted[(Math.ceil(p / 100.0 * n).toInt() - 1).coerceIn(0, n - 1)] }
        val w = Window(total, values, if (n == 0) null else sorted[n - 1])
        next = 0; size = 0; total = 0
        return w
    }

    /** [count]: samples added in the window (may exceed the capacity); [values] in the order asked; [max]. */
    class Window(val count: Long, val values: List<Long?>, val max: Long?)
}

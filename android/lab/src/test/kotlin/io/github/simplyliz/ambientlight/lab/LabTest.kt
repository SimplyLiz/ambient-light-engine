package io.github.simplyliz.ambientlight.lab

import io.github.simplyliz.ambientlight.field.Algorithms
import io.github.simplyliz.ambientlight.Layout
import io.github.simplyliz.ambientlight.Side
import io.github.simplyliz.ambientlight.Transfer
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.lang.management.ManagementFactory

class LabTest {
    @get:Rule val tmp = TemporaryFolder()

    @Test fun `every synthetic clip exists at all three capture sizes`() {
        for ((w, h) in listOf(64 to 36, 128 to 72, 256 to 144)) for (c in Generator.all(w, h)) {
            assertTrue(c.frames.isNotEmpty())
            c.frames.forEach { assertEquals(w * h, it.size) }
        }
    }

    @Test fun `a clip survives PNG and its sidecar unchanged`() {
        val c = Generator.generate("skin-tones", 64, 36)
        val dir = File(tmp.root, "skin")
        Clip(c.name, c.width, c.height, Transfer.PQ, 10, c.frames).write(dir)
        val back = Clip.read(dir)
        assertEquals(Transfer.PQ, back.transfer)
        assertEquals(c.frames.size, back.frames.size)
        c.frames.zip(back.frames).forEach { (a, b) -> assertArrayEquals(a, b) }
        assertEquals(Transfer.SDR, Clip.read(dir, Transfer.SDR).transfer)
    }

    @Test fun `metrics - a static clip is still, the scene cut is found, B is its own luminance reference`() {
        val layout = Layout()
        val still = Generator.generate("static-patches", 64, 36)
        val b = Replay.run(still, "B", layout, warmups = 0)
        val m = Metrics.of(still, b, b, layout, Metrics.cuts(still))
        assertEquals(0.0, m.getValue("hue_max"), 1e-9)
        assertEquals(1.0, m.getValue("peak_ratio_max"), 1e-9)
        assertTrue(Metrics.cuts(still).isEmpty())
        val cut = Generator.generate("scene-cut", 64, 36)
        assertEquals(setOf(20), Metrics.cuts(cut))
        val mc = Metrics.of(cut, Replay.run(cut, "A", layout, 0), Replay.run(cut, "B", layout, 0), layout, setOf(20))
        assertEquals(0.0, mc.getValue("response_frames"), 1e-9) // stateless: the step is complete in the cut frame
    }

    @Test fun `D keeps the bright detail of the night clip dark`() {
        val clip = Generator.generate("bright-detail", 64, 36)
        val layout = Layout()
        val m = Metrics.of(clip, Replay.run(clip, "D", layout, 0), Replay.run(clip, "B", layout, 0), layout, emptySet())
        assertTrue("peak ${m["peak_ratio_max"]}", m.getValue("peak_ratio_max") <= 1.05)
    }

    @Test fun `no reducer allocates per field`() {
        val mx = ManagementFactory.getThreadMXBean() as com.sun.management.ThreadMXBean
        val clip = Generator.generate("gradient-pan", 128, 72)
        val frame = clip.srgb[0]
        for ((name, def) in Algorithms.all) {
            val r = def.second()
            val out = IntArray(3)
            fun once() { for (f in 0 until 7) { r.reduce(frame, 128, 0, 19, f * 10, f * 10 + 10, Side.LEFT, out); r.reduce(frame, 128, 109, 128, f * 10, f * 10 + 10, Side.RIGHT, out) } }
            repeat(5000) { once() }
            val before = mx.getThreadAllocatedBytes(Thread.currentThread().id)
            repeat(1000) { once() }
            val bytes = mx.getThreadAllocatedBytes(Thread.currentThread().id) - before
            assertTrue("$name allocated $bytes bytes in 1000 frames", bytes < 4096)
        }
    }

    @Test fun `run writes frames, timelines, metrics and the index page`() {
        val clips = File(tmp.root, "clips")
        Generator.generate("object-across-edge", 64, 36).write(File(clips, "object-across-edge"))
        val out = File(tmp.root, "out")
        runReport(clips, out, listOf("A", "F"), Layout(), null, frames = true)
        assertTrue(File(out, "index.html").readText().contains("\"object-across-edge\""))
        assertEquals(3, File(out, "metrics.csv").readLines().size)
        assertTrue(File(out, "object-across-edge/timeline-F.png").exists())
        assertEquals(40, File(out, "object-across-edge/frames").list()!!.size)
    }
}

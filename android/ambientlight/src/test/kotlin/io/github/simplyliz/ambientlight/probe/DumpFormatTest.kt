package io.github.simplyliz.ambientlight.probe

import org.junit.Assert.assertEquals
import org.junit.Test
import javax.imageio.ImageIO

class DumpFormatTest {
    @Test fun `names sort in frame order`() {
        assertEquals("frame-000000", DumpFormat.name(0))
        assertEquals("frame-000123", DumpFormat.name(123))
        val names = listOf(10, 9, 100, 1).map(DumpFormat::name).sorted()
        assertEquals(listOf(1, 9, 10, 100).map(DumpFormat::name), names)
    }

    @Test fun `png holds the bytes unchanged, rows from the top`() {
        val w = 3; val h = 2
        val rgba = ByteArray(w * h * 4) { i -> if (i % 4 == 3) 0xff.toByte() else (i * 10).toByte() }
        val img = ImageIO.read(DumpFormat.png(rgba, w, h).inputStream())
        assertEquals(w, img.width); assertEquals(h, img.height)
        for (y in 0 until h) for (x in 0 until w) {
            val o = (y * w + x) * 4
            val argb = img.getRGB(x, y)
            assertEquals(rgba[o].toInt() and 0xff, argb shr 16 and 0xff)
            assertEquals(rgba[o + 1].toInt() and 0xff, argb shr 8 and 0xff)
            assertEquals(rgba[o + 2].toInt() and 0xff, argb and 0xff)
            assertEquals(0xff, argb ushr 24)
        }
    }

    @Test fun `frame sidecar`() {
        val json = DumpFormat.frameJson(3, 30, "frame-000003.png", 64, 36, "argb8888", "sRGB IEC61966-2.1", "PQ", null, 1234, 18000)
        assertEquals("""{"index":3,"copy":30,"file":"frame-000003.png","width":64,"height":36,"bitmap":"argb8888",""" +
            """"colorSpace":"sRGB IEC61966-2.1","transfer":"PQ","positionMs":null,"uptimeMs":1234,"copyUs":18000}""", json)
    }

    @Test fun `run json carries the labels`() {
        val json = DumpFormat.runJson("4k-pq", 128, 72, "f16-ext", "rgba16f-le", null, "SDR", 10, linkedMapOf("clip" to "a\"b", "n" to 1.5))
        assertEquals("""{"format":"ambientlight-dump/1","run":"4k-pq","width":128,"height":72,"bitmap":"f16-ext","pixel":"rgba16f-le",""" +
            """"colorSpace":null,"transfer":"SDR","every":10,"labels":{"clip":"a\"b","n":1.5}}""", json)
    }

    @Test fun `json writes lists, nested maps and no NaN`() {
        assertEquals("""{"a":[1,null,true],"b":{"c":null}}""", Json.write(linkedMapOf("a" to listOf(1, null, true), "b" to mapOf("c" to Double.NaN))))
    }
}

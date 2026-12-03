package io.github.simplyliz.ambientlight.lab

/** A small JSON reader for the lab's own files (pattern JSON, dump run.json): objects, arrays, numbers, strings, literals. */
object Json {
    fun parse(text: String): Any? = Reader(text).run { value().also { skip(); require(i == s.length) { "trailing data at $i" } } }

    private class Reader(val s: String) {
        var i = 0
        fun skip() { while (i < s.length && s[i].isWhitespace()) i++ }
        fun value(): Any? {
            skip()
            return when (val c = s[i]) {
                '{' -> obj()
                '[' -> list()
                '"' -> string()
                't' -> { i += 4; true }
                'f' -> { i += 5; false }
                'n' -> { i += 4; null }
                else -> { val j = i; while (i < s.length && (s[i].isDigit() || s[i] in "+-.eE")) i++
                    require(i > j) { "unexpected '$c' at $j" }; s.substring(j, i).toDouble() }
            }
        }
        fun obj(): Map<String, Any?> {
            i++; val m = LinkedHashMap<String, Any?>(); skip()
            if (s[i] == '}') { i++; return m }
            while (true) {
                skip(); val k = string(); skip(); expect(':'); m[k] = value(); skip()
                if (s[i++] == '}') return m
            }
        }
        fun list(): List<Any?> {
            i++; val l = ArrayList<Any?>(); skip()
            if (s[i] == ']') { i++; return l }
            while (true) { l.add(value()); skip(); if (s[i++] == ']') return l }
        }
        fun expect(c: Char) { require(s[i] == c) { "expected '$c' at $i" }; i++ }
        fun string(): String {
            expect('"'); val b = StringBuilder()
            while (s[i] != '"') {
                if (s[i] == '\\') { i++; when (val e = s[i]) { 'n' -> b.append('\n'); 't' -> b.append('\t'); 'u' -> { b.append(s.substring(i + 1, i + 5).toInt(16).toChar()); i += 4 }; else -> b.append(e) } }
                else b.append(s[i])
                i++
            }
            i++; return b.toString()
        }
    }
}

@Suppress("UNCHECKED_CAST") internal fun Any?.obj() = this as Map<String, Any?>
@Suppress("UNCHECKED_CAST") internal fun Any?.arr() = this as List<Any?>
internal fun Any?.num() = (this as Number).toDouble()

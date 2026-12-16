package io.github.jarvis.companion

import io.github.jarvis.companion.voice.BiasingWords
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BiasingWordsTest {
    @Test fun parseTrimsSplitsAndDedupes() {
        assertEquals(listOf("Jarvis", "alex"),BiasingWords.parse(" Jarvis, alex\n jarvis ,, Alex\r\n"))
    }

    @Test fun parseEmpty() {
        assertTrue(BiasingWords.parse("").isEmpty())
        assertTrue(BiasingWords.parse(" , \n ").isEmpty())
    }

    @Test fun parseStripsControlCharsAndLimits() {
        assertEquals(listOf("ab"), BiasingWords.parse("a\u0000b\u0007"))
        assertEquals(40, BiasingWords.parse("x".repeat(80)).single().length)
        val many = (1..150).joinToString(",") { "w$it" }
        assertEquals(100, BiasingWords.parse(many).size)
    }

    @Test fun defaultIsJarvis() = assertEquals(listOf("Jarvis"), BiasingWords.parse(BiasingWords.DEFAULT))

    @Test fun applyOnlyOnApi33AndNonEmpty() {
        val got = mutableListOf<Pair<String, List<String>>>()
        val put = { k: String, v: ArrayList<String> -> got.add(k to v); Unit }
        assertTrue(BiasingWords.apply(listOf("Jarvis"), 33, put))
        assertTrue(BiasingWords.apply(listOf("Jarvis"), 34, put))
        assertFalse(BiasingWords.apply(listOf("Jarvis"), 32, put))
        assertFalse(BiasingWords.apply(listOf("Jarvis"), 30, put))
        assertFalse(BiasingWords.apply(emptyList(), 34, put))
        assertEquals(2, got.size)
        assertEquals("android.speech.extra.BIASING_STRINGS", got[0].first)
    }
}

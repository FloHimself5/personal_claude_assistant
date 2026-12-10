package io.github.jarvis.companion

import io.github.jarvis.companion.data.PairLink
import io.github.jarvis.companion.data.hexArgb
import io.github.jarvis.companion.ui.Seg
import io.github.jarvis.companion.ui.parseMarkdown
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ParsingTest {
    @Test
    fun pairLinkParses() {
        val link = PairLink.parse("jarvis://pair?url=https%3A%2F%2Fhost.example.ts.net%2F&code=ABCD-2345")
        assertEquals(PairLink("https://host.example.ts.net", "ABCD-2345"), link)
    }

    @Test
    fun pairLinkRejectsBadInput() {
        assertNull(PairLink.parse("https://example.com"))
        assertNull(PairLink.parse("jarvis://pair?code=X"))
        assertNull(PairLink.parse("jarvis://pair?url=ftp%3A%2F%2Fx&code=X"))
    }

    @Test
    fun instanceColourParses() {
        assertEquals(0xFF7C4DFFL, hexArgb("#7c4dff"))
        assertNull(hexArgb(""))
        assertNull(hexArgb("red"))
        assertNull(hexArgb("#12345"))
    }

    @Test
    fun markdownRuns() {
        val segs = parseMarkdown("Hi **you**, *see* `x` [doc](https://a.b/c) and https://e.f/g.")
        assertEquals(
            listOf(
                Seg("Hi "), Seg("you", bold = true), Seg(", "), Seg("see", italic = true), Seg(" "),
                Seg("x", code = true), Seg(" "), Seg("doc", url = "https://a.b/c"), Seg(" and "),
                Seg("https://e.f/g", url = "https://e.f/g"), Seg("."),
            ),
            segs,
        )
    }

    @Test
    fun markdownLeavesPlainTextAlone() {
        assertEquals(listOf(Seg("2 * 3 = 6 and snake_case")), parseMarkdown("2 * 3 = 6 and snake_case"))
    }
}

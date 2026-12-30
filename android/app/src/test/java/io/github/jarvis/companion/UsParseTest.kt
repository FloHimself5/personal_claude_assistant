package io.github.jarvis.companion

import io.github.jarvis.companion.data.UsParse
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class UsParseTest {
    @Test
    fun parsesBucketAndProposals() {
        val b = UsParse.bucket(
            JSONObject(
                """{"deck":[{"id":1,"title":"Rome","kind":"trip","link":""}],"matches":[],
                "done":[{"id":2,"title":"Picnic","kind":"try","done_at":"2026-12-07","done_note":"Fun"}]}""",
            ),
        )
        assertEquals("Rome", b.deck[0].title)
        assertEquals("2026-12-07", b.done[0].doneAt)
        val p = UsParse.proposals(JSONObject("""{"proposals":[{"day":"Friday","start":"2026-12-11T18:30:00+01:00","title":"Pasta","hints":["60 EUR"],"link":"x"}]}"""))
        assertEquals("18:30", UsParse.time(p[0].start))
        assertEquals(listOf("60 EUR"), p[0].hints)
    }

    @Test
    fun swipeDirection() {
        assertEquals("yes", UsParse.swipeVote(200f))
        assertEquals("no", UsParse.swipeVote(-200f))
        assertNull(UsParse.swipeVote(20f))
    }
}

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

    @Test
    fun parsesPresenceAndLabels() {
        val p = UsParse.presence(
            JSONObject(
                """{"share":true,"me":{"state":"home","eta_min":null,"paused":false,"paused_until":null},
                "partner":{"name":"Sam","state":"on_the_way","eta_min":20,"updated_at":"2026-12-10T17:00:00+00:00"}}""",
            ),
        )
        assertEquals("Sam: on the way · ~20 min", UsParse.partnerLine(p, S))
        assertEquals("home", UsParse.presenceLabel(p.me, S))
        assertEquals(false, p.paused)
        val q = UsParse.presence(JSONObject("""{"share":false,"me":{"state":"off"},"partner":null}"""))
        assertNull(UsParse.partnerLine(q, S))
        assertEquals("not shared", UsParse.presenceLabel(q.me, S))
        val r = UsParse.presence(JSONObject("""{"share":true,"me":{"state":"paused","paused":true,"paused_until":"2026-12-10T19:00:00+00:00"},"partner":{"name":"Sam","state":"weird"}}"""))
        assertEquals("Sam: unknown", UsParse.partnerLine(r, S))
        assertEquals("19:00", UsParse.time(r.pausedUntil!!))
        assertEquals("Paused until 19:00", UsParse.mineLine(r, S))
        assertEquals("not shared", UsParse.mineLine(r.copy(share = false), S)) // off wins over an old pause
        assertEquals("home", UsParse.mineLine(p, S))
        assertEquals(true, p.location) // older servers do not say it
        assertEquals(false, p.canSwitch) // ... and have no switch: the app does not offer one
        assertEquals(true, UsParse.presence(JSONObject("""{"share":false,"location":true}""")).canSwitch)
        assertEquals(false, UsParse.presence(JSONObject("""{"share":true,"location":false}""")).location)
    }
}

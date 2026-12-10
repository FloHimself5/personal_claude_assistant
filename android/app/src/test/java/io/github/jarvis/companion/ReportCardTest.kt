package io.github.jarvis.companion

import io.github.jarvis.companion.data.CardRow
import io.github.jarvis.companion.data.CardStat
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.notify.NotifyRules
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ReportCardTest {
    private val report = """
        {"id": "7", "role": "assistant", "text": "x", "created": 1000.0, "actions_open": true, "importance": "alert",
         "card": {"title": "3 leads to check", "subtitle": "Ad pages timed out.", "accent": "attention",
                  "sections": [], "buttons": [{"label": "Open full report", "action_id": "", "url": "https://h/tasks/1"}],
                  "footer": "", "kind": "report", "header": "💼 Jobhunt · 2 min", "chip": "needs you",
                  "stats": [{"label": "verified", "value": "0"}],
                  "rows": [{"text": "ML Engineer · Acme", "meta": "Berlin", "done": "",
                            "buttons": [{"label": "Check", "action_id": "Check · 1", "url": ""}]},
                           {"text": "Run the log script?", "meta": "", "done": "✓ Allow", "buttons": []}],
                  "url": "https://h/tasks/1"}}
    """.trimIndent()

    @Test
    fun parsesReportCardFields() {
        val card = parseMessage(JSONObject(report)).card!!
        assertEquals("report", card.kind)
        assertEquals("💼 Jobhunt · 2 min", card.header)
        assertEquals("needs you", card.chip)
        assertEquals(listOf(CardStat("verified", "0")), card.stats)
        assertEquals("Check · 1", card.rows[0].buttons.single().actionId)
        assertEquals(CardRow("Run the log script?", "", emptyList(), "✓ Allow"), card.rows[1])
        assertEquals("https://h/tasks/1", card.url)
        assertFalse(card.isQuiet)
    }

    @Test
    fun oldCardsStillParse() {
        val m = parseMessage(JSONObject("""{"id": "1", "role": "assistant", "text": "t", "card": {"title": "T", "buttons": []}}"""))
        assertEquals("", m.card!!.kind)
        assertTrue(m.card!!.rows.isEmpty() && m.card!!.stats.isEmpty())
    }

    @Test
    fun quietLinesNeverNotify() {
        val quiet = parseMessage(
            JSONObject("""{"id": "2", "role": "assistant", "text": "x", "created": 1000.0, "importance": "low",
                "card": {"title": "📬 1 LinkedIn mail → Netzwerke", "kind": "quiet", "url": "https://h/tasks/2"}}"""),
        )
        assertTrue(quiet.card!!.isQuiet)
        assertEquals("low", quiet.importance)
        assertFalse(NotifyRules.shouldPost("message.created", quiet, false, 1001.0))
        assertTrue(NotifyRules.shouldPost("message.created", parseMessage(JSONObject(report)), false, 1001.0))
    }
}

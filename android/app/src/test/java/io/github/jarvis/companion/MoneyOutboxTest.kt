package io.github.jarvis.companion

import io.github.jarvis.companion.data.MoneyOp
import io.github.jarvis.companion.data.MoneyOutbox
import io.github.jarvis.companion.data.MoneyOverlay
import io.github.jarvis.companion.data.MoneyRow
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class MoneyOutboxTest {
    private fun row(id: String, cents: Long) = MoneyRow(id, "2026-12-01", "Rent", "home", "expense", "a", "Alex", cents, "EUR")

    @Test
    fun outboxSurvivesReload() {
        val f = File.createTempFile("outbox", ".json").apply { deleteOnExit() }
        MoneyOutbox(f).add(MoneyOp("1", "add", "e1", JSONObject().put("description", "x"), 1L))
        val again = MoneyOutbox(f).all()
        assertEquals(1, again.size)
        assertEquals("e1", again[0].entryId)
        MoneyOutbox(f).remove("1")
        assertTrue(MoneyOutbox(f).all().isEmpty())
    }

    @Test
    fun overlayShowsPendingAddEditAndDelete() {
        val rows = listOf(row("r1", 1000), row("r2", 500))
        val add = MoneyOp("o1", "add", "n1", JSONObject().put("description", "Tea").put("amount_cents", 300).put("date", "2026-12-02").put("payer", "a"), 1)
        val edit = MoneyOp("o2", "patch", "r1", JSONObject().put("amount_cents", 1200), 2)
        val del = MoneyOp("o3", "delete", "r2", JSONObject(), 3)
        val (out, delta) = MoneyOverlay.apply(rows, listOf(add, edit, del), mapOf("a" to "Alex"), "EUR")
        assertEquals(listOf("n1", "r1"), out.map { it.id })
        assertTrue(out.all { it.pending })
        assertEquals(300 + 200 - 500L, delta)
    }
}

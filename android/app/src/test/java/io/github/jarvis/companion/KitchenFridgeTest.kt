package io.github.jarvis.companion

import io.github.jarvis.companion.data.Fridge
import io.github.jarvis.companion.data.FridgeTone
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class KitchenFridgeTest {
    private val json = JSONObject(
        """{"items": [
            {"id": 3, "product_id": 1, "product": "Schinken", "qty": 120, "unit": "g", "best_before": "2026-03-08", "days_left": -2, "expired": true},
            {"id": 5, "product_id": 2, "product": "Skyr", "qty": 2, "unit": "pcs", "best_before": "2026-03-11", "days_left": 1, "expired": false},
            {"id": 7, "product_id": 4, "product": "Dings", "qty": 1, "unit": "pcs", "best_before": null, "days_left": null, "expired": false}
        ]}""",
    )

    @Test
    fun parsesRows() {
        val rows = Fridge.rows(json)
        assertEquals(listOf(3, 5, 7), rows.map { it.id })
        assertTrue(rows[0].expired)
        assertEquals(-2, rows[0].daysLeft)
        assertNull(rows[2].daysLeft)
        assertNull(rows[2].bestBefore)
        assertFalse(rows[1].expired)
        assertEquals("Skyr · 2 Stk", Fridge.rowLabel(rows[1]))
        assertEquals("Schinken · 120 g", Fridge.rowLabel(rows[0]))
        assertTrue(Fridge.rows(JSONObject("{}")).isEmpty())
    }

    @Test
    fun daysLeftChip() {
        assertEquals(FridgeTone.Expired, Fridge.tone(-1))
        assertEquals(FridgeTone.Soon, Fridge.tone(0))
        assertEquals(FridgeTone.Soon, Fridge.tone(2))
        assertEquals(FridgeTone.Fine, Fridge.tone(3))
        assertEquals(FridgeTone.Undated, Fridge.tone(null))
        assertEquals("Expired", Fridge.daysLabel(-3, S))
        assertEquals("Today", Fridge.daysLabel(0, S))
        assertEquals("Tomorrow", Fridge.daysLabel(1, S))
        assertEquals("5 days", Fridge.daysLabel(5, S))
        assertEquals("No date", Fridge.daysLabel(null, S))
    }
}

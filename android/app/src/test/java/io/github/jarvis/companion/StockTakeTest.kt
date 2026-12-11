package io.github.jarvis.companion

import io.github.jarvis.companion.data.StockTakeLogic
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class StockTakeTest {
    private val proposal = JSONObject(
        """{"rows":[
          {"product_id":1,"name":"Milk","category":"dairy","in_stock_qty":1,"seen_qty":2,"unit":"pcs","action":"update","confidence":0.9},
          {"product_id":null,"name":"Yoghurt","category":"dairy","in_stock_qty":0,"seen_qty":3,"unit":"pcs","action":"new","confidence":0.4},
          {"product_id":2,"name":"Butter","category":null,"in_stock_qty":250,"seen_qty":0,"unit":"g","action":"not_seen","confidence":1.0}
        ]}""",
    )

    @Test
    fun parseAndInitial() {
        val rows = StockTakeLogic.initial(StockTakeLogic.parse(proposal))
        assertEquals(3, rows.size)
        assertTrue(rows[0].checked && rows[1].checked)
        assertFalse(rows[2].checked)
        assertTrue(rows[1].unsure && !rows[0].unsure)
        assertEquals(2.0, rows[0].qty, 0.0)
        assertEquals(null, rows[1].p.productId)
    }

    @Test
    fun applyKeepsNotSeenUnlessRemoveAndSetsQuantity() {
        var rows = StockTakeLogic.initial(StockTakeLogic.parse(proposal))
        var arr = StockTakeLogic.applyRows(rows)
        assertEquals(2, arr.length()) // not-seen butter is not sent
        assertEquals(1, arr.getJSONObject(0).getInt("product_id"))
        assertEquals(2.0, arr.getJSONObject(0).getDouble("qty"), 0.0)
        assertEquals("Yoghurt", arr.getJSONObject(1).getString("name"))
        assertEquals("dairy", arr.getJSONObject(1).getString("category"))

        rows = rows.mapIndexed { i, r -> if (i == 2) r.copy(remove = true) else if (i == 0) r.copy(checked = false) else r }
        arr = StockTakeLogic.applyRows(rows)
        assertEquals(2, arr.length()) // milk unchecked (skipped); yoghurt + butter removal
        assertTrue(arr.getJSONObject(1).getBoolean("remove"))
        assertEquals(2, arr.getJSONObject(1).getInt("product_id"))
        assertEquals("fridge", StockTakeLogic.applyBody("fridge", rows).getString("location"))
    }

    @Test
    fun stepperAndSummary() {
        assertEquals(0.0, StockTakeLogic.bump(1.0, -5.0), 0.0)
        assertEquals(50.0, StockTakeLogic.step("g"), 0.0)
        assertEquals(1.0, StockTakeLogic.step("pcs"), 0.0)
        val t = StockTakeLogic.summary(JSONObject("""{"summary":{"updated":3,"created":1,"removed":2}}"""))
        assertEquals(Triple(3, 1, 2), t)
    }

    @Test
    fun moveRowsAndDuplicates() {
        val o = JSONObject(
            """{"rows":[{"product_id":4,"name":"Eggs","action":"move","seen_qty":4,"unit":"pcs","confidence":1,
            "from":[{"location":"storage","qty":6,"unit":"pcs"}]}]}""",
        )
        val rows = StockTakeLogic.initial(StockTakeLogic.parse(o))
        assertTrue(rows[0].isMove && rows[0].move)
        assertEquals("storage", rows[0].p.from[0].location)
        assertTrue(StockTakeLogic.applyRows(rows).getJSONObject(0).getBoolean("move"))
        val both = StockTakeLogic.applyRows(listOf(rows[0].copy(move = false)))
        assertEquals(false, both.getJSONObject(0).getBoolean("move"))
        val d = StockTakeLogic.parseDuplicates(
            JSONObject("""{"items":[{"product_id":1,"name":"Milk","places":[{"location":"fridge","qty":1,"unit":"l"},{"location":"storage","qty":2,"unit":"l"}]}]}"""),
        )
        assertEquals(2, d[0].places.size)
    }
}

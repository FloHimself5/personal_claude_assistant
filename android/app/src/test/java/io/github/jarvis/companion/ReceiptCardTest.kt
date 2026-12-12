package io.github.jarvis.companion

import io.github.jarvis.companion.data.MoneyReceipt
import io.github.jarvis.companion.data.ReceiptCardLogic
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ReceiptCardTest {
    private val json = """{"v":1,"store":"Shop","date":"2026-12-10","currency":"EUR","total_cents":350,
      "items":[{"name":"Milk","qty":2,"unit_cents":125,"total_cents":250},{"name":"Bread","qty":1,"total_cents":100}]}"""

    @Test
    fun parsesValidReceipt() {
        val r = ReceiptCardLogic.parse(json)!!
        assertEquals("Shop", r.store)
        assertEquals(350L, r.totalCents)
        assertEquals(listOf("Milk", "Bread"), r.items.map { it.name })
        assertEquals(125L, r.items[0].unitCents)
        assertNull(r.items[1].unitCents)
    }

    @Test
    fun invalidOrUnknownJsonIsNull() {
        assertNull(ReceiptCardLogic.parse("not json"))
        assertNull(ReceiptCardLogic.parse("""{"v":2,"total_cents":1,"items":[]}"""))
        assertNull(ReceiptCardLogic.parse("""{"v":1,"items":[]}"""))
        assertNull(ReceiptCardLogic.parse("""{"v":1,"total_cents":1,"items":[{"qty":1}]}"""))
    }

    @Test
    fun hidesTxtWhenJsonTwinExists() {
        val files = listOf(MoneyReceipt("receipt-2026-12-10.txt", "text/plain"), MoneyReceipt("receipt-2026-12-10.json", "application/json"), MoneyReceipt("bon.txt", "text/plain"))
        assertEquals(listOf("receipt-2026-12-10.json", "bon.txt"), ReceiptCardLogic.listed(files).map { it.name })
        val only = listOf(MoneyReceipt("receipt-2026-12-10.txt", "text/plain"))
        assertEquals(only, ReceiptCardLogic.listed(only))
        assertTrue(ReceiptCardLogic.isCardName("receipt-2026-12-10.json"))
        assertFalse(ReceiptCardLogic.isCardName("data.json"))
    }

    @Test
    fun formatsQuantities() {
        val r = ReceiptCardLogic.parse(json)!!
        assertEquals("2 × 1,25 €", ReceiptCardLogic.qtyLine(r.items[0], "EUR"))
        assertNull(ReceiptCardLogic.qtyLine(r.items[1], "EUR"))
        assertEquals("0,5", ReceiptCardLogic.qty(0.5))
    }
}

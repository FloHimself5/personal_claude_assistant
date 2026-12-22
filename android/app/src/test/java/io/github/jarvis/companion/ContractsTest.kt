package io.github.jarvis.companion

import io.github.jarvis.companion.data.ContractsLogic
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ContractsTest {
    private val json = JSONObject(
        """{"contracts":[
          {"id":1,"name":"Gym","category":"gym","amount_cents":2990,"currency":"EUR","interval":"monthly","start":"2026-01-15",
           "min_term":"12 months","notice":"1 month","renewal":"monthly","cancelled_for":"","monthly_cents":2990,"yearly_cents":35880,
           "end":"2027-01-15","notice_by":"2026-12-15","days_left":4,"ended":false},
          {"id":2,"name":"Video","category":"streaming","amount_cents":1399,"interval":"monthly","monthly_cents":1399,
           "yearly_cents":16788,"end":null,"notice_by":null,"days_left":null,"ended":false},
          {"id":3,"name":"Cloud","category":"software","amount_cents":12000,"interval":"yearly","monthly_cents":1000,
           "yearly_cents":12000,"end":"2027-02-01","notice_by":"2026-12-20","days_left":9,"cancelled_for":"2027-02-01","ended":false}],
         "totals":[{"currency":"EUR","monthly_cents":5389,"yearly_cents":64668,
           "by_category":[{"category":"gym","monthly_cents":2990,"yearly_cents":35880}]}],
         "suggestions":[{"key":"exp:netflix","source":"expenses","text":"Looks like a monthly subscription","name":"Netflix",
           "category":"streaming","amount_cents":1399,"currency":"EUR","interval":"monthly"}]}""",
    )

    @Test
    fun parsesContractsTotalsAndSuggestions() {
        val d = ContractsLogic.parse(json)
        assertEquals(3, d.items.size)
        assertEquals("2026-12-15", d.items[0].noticeBy)
        assertNull(d.items[1].noticeBy)
        assertNull(d.items[1].daysLeft)
        assertEquals(5389L, d.totals[0].monthlyCents)
        assertEquals("gym" to 2990L, d.totals[0].byCategory[0])
        assertEquals("exp:netflix", d.suggestions[0].key)
    }

    @Test
    fun nextNoticeSkipsCancelledAndUndated() {
        val items = ContractsLogic.parse(json).items
        assertEquals(1, ContractsLogic.nextNotice(items)?.id)
        assertNull(ContractsLogic.nextNotice(items.filter { it.id != 1 }))
    }

    @Test
    fun amountAndDateInput() {
        assertEquals(1399L, ContractsLogic.cents("13,99"))
        assertEquals(1200L, ContractsLogic.cents(" 12 "))
        assertNull(ContractsLogic.cents("abc"))
        assertNull(ContractsLogic.cents("-1"))
        assertTrue(ContractsLogic.dateOk("2026-02-28"))
        assertTrue(ContractsLogic.dateOk(""))
        assertFalse(ContractsLogic.dateOk("2026-02-30"))
    }

    @Test
    fun intentIsParsedAndSent() {
        assertEquals("cancel", ContractsLogic.item(JSONObject("""{"id": 1, "name": "Gym", "intent": "cancel"}""")).intent)
        assertEquals("keep", ContractsLogic.item(JSONObject("""{"id": 1, "name": "Gym", "intent": "weird"}""")).intent)
        assertEquals("keep", ContractsLogic.item(JSONObject("""{"id": 1, "name": "Gym"}""")).intent)
        val b = ContractsLogic.body("Gym", "", "gym", 100, "monthly", "2026-01-15", "", "", false, "none", "unused")
        assertEquals("unused", b.getString("intent"))
    }

    @Test
    fun formBodyCarriesTermAndNotice() {
        val b = ContractsLogic.body(" Gym ", "", "gym", 2990, "monthly", "2026-01-15", "12 months", "1 month", true, "yearly")
        assertEquals("Gym", b.getString("name"))
        assertEquals(2990L, b.getLong("amount_cents"))
        assertEquals("1 month", b.getString("notice"))
        assertTrue(b.getBoolean("end_of_month"))
        assertEquals("yearly", b.getString("renewal"))
    }

    @Test
    fun aFailedSaveKeepsTheFormOpenAndSaysWhy() {
        var code = 400
        var closed = 0
        TestServer { r -> if (r.startsWith("GET")) 200 to json.toString() else code to (if (code == 200) "{}" else """{"detail":"start must be a date"}""") }.use { server ->
            var api: io.github.jarvis.companion.data.Api? = io.github.jarvis.companion.data.Api(server.url, "t")
            val c = io.github.jarvis.companion.ui.ContractsController(kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.Unconfined)) { api }
            c.save(null, JSONObject()) { closed++ }
            TestServer.until { !c.state.value.saving }
            assertEquals("start must be a date", c.state.value.error)
            assertEquals(0, closed)

            val working = api
            api = null // not paired / no server
            c.save(1, JSONObject()) { closed++ }
            assertEquals("", c.state.value.error)
            assertEquals(0, closed)

            api = working
            code = 200
            c.save(1, JSONObject()) { closed++ }
            TestServer.until { closed == 1 && c.state.value.loaded }
            assertNull(c.state.value.error)
        }
    }
}

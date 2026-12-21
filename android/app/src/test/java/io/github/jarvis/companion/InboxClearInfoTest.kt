package io.github.jarvis.companion

import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.ui.InboxUi
import io.github.jarvis.companion.ui.afterClear
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** "Clear info (n)": shown only by newer servers, clears information at once, never an ask. */
class InboxClearInfoTest {
    private val json = """{"count":3,"info_count":2,"items":[
        {"id":"autonomy:1","kind":"approval","title":"Reply draft","ask":true,"urgency":"high"},
        {"id":"msg:7","kind":"digest","title":"Digest","ask":false,"urgency":"low"},
        {"id":"msg:8","kind":"digest","title":"Digest","ask":false,"urgency":"low"}]}"""

    @Test
    fun parsesInfoCountAndAsk() {
        val all = InboxLogic.parseAll(JSONObject(json))
        assertEquals(2, all.infoCount)
        assertEquals(listOf(true, false, false), all.items.map { it.ask })
        assertTrue(InboxLogic.canClearInfo(all.infoCount))
    }

    @Test
    fun olderServerHidesTheAction() {
        val all = InboxLogic.parseAll(JSONObject("""{"count":1,"items":[{"id":"x","kind":"other","title":"t"}]}"""))
        assertNull(all.infoCount)
        assertNull(all.items[0].ask)
        assertFalse(InboxLogic.canClearInfo(all.infoCount))
        assertFalse(InboxLogic.canClearInfo(0))
    }

    @Test
    fun clearRemovesInfoButNeverAsks() {
        val all = InboxLogic.parseAll(JSONObject(json))
        val ui = InboxUi(items = all.items, count = all.count, infoCount = all.infoCount)
        // even if the server answered with an ask's id, it stays
        val after = afterClear(ui, InboxLogic.clearedIds(JSONObject("""{"ids":["msg:7","msg:8","autonomy:1"],"count":3}""")))
        assertEquals(listOf("autonomy:1"), after.items.map { it.id })
        assertEquals(1, after.count)
        assertEquals(0, after.infoCount)
        assertFalse(InboxLogic.canClearInfo(after.infoCount))
        assertEquals("info", InboxLogic.clearBody().getString("scope"))
    }
}

package io.github.jarvis.companion

import io.github.jarvis.companion.data.ShopEntry
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.widget.SceneRef
import io.github.jarvis.companion.widget.WidgetLogic
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WidgetLogicTest {
    private fun shop(id: Int, text: String, qty: Double?, unit: String?, by: String? = null) = ShopEntry(id, text, qty, unit, "user", by)
    private fun scene(n: Int) = SceneRef("s$n", "Scene $n", "Room")
    private fun row(kind: String, title: String, detail: String = "", done: Boolean = false, time: String? = null) =
        TodayItem(time, kind, title, detail, done, null)

    @Test
    fun shopLinesFormatQtyAndOtherInstance() {
        val l = WidgetLogic.shopLines(
            listOf(shop(1, "Milk", 2000.0, "ml", "bob"), shop(2, "Eggs", 6.0, "pcs", "me"), shop(3, "Bread", null, null)),
            me = "me",
            max = 5,
        )
        assertEquals("2 l", l[0].qty)
        assertEquals("by bob", l[0].by)
        assertEquals("6 Stk", l[1].qty)
        assertNull(l[1].by)
        assertEquals("", l[2].qty)
    }

    @Test
    fun shopLinesAreCappedAndCounted() {
        val items = (1..6).map { shop(it, "x$it", null, null) }
        assertEquals(3, WidgetLogic.shopLines(items, "", 3).size)
        assertEquals("+3 more", WidgetLogic.more(6, 3))
        assertNull(WidgetLogic.more(3, 3))
    }

    @Test
    fun rowsFollowHeight() {
        assertEquals(1, WidgetLogic.rowsFor(60))
        assertEquals(2, WidgetLogic.rowsFor(120))
        assertEquals(7, WidgetLogic.rowsFor(300))
    }

    @Test
    fun todayRowsSkipFinishedAndCapAtThree() {
        val items = listOf(row("event", "a", done = true), row("event", "b"), row("todo", "c"), row("job", "d"), row("event", "e"))
        assertEquals(listOf("b", "c", "d"), WidgetLogic.todayRows(items).map { it.title })
    }

    @Test
    fun todayTimeAndAlert() {
        assertEquals("10:12", WidgetLogic.todayTime(row("leave", "x", time = "2026-12-10T10:12:00+01:00")))
        assertEquals("All day", WidgetLogic.todayTime(row("event", "x")))
        assertTrue(WidgetLogic.todayAlert(row("leave", "x", "U2 10:17 · +4 min")))
        assertTrue(WidgetLogic.todayAlert(row("leave", "x", "Connection cancelled")))
        assertFalse(WidgetLogic.todayAlert(row("leave", "x", "U2 10:17")))
    }

    @Test
    fun defaultsToFirstThreeScenes() {
        val all = (1..5).map(::scene)
        assertEquals(listOf("s1", "s2", "s3"), WidgetLogic.selectScenes(all, null).map { it.id })
    }

    @Test
    fun savedSelectionKeepsOrderDropsVanishedAndCaps() {
        val all = (1..6).map(::scene)
        assertEquals(listOf("s5", "s2"), WidgetLogic.selectScenes(all, listOf("s5", "gone", "s2")).map { it.id })
        assertEquals(4, WidgetLogic.selectScenes(all, listOf("s1", "s2", "s3", "s4", "s5")).size)
        assertTrue(WidgetLogic.selectScenes(all, emptyList()).isEmpty())
    }

    @Test
    fun selectionPersistsAsString() {
        assertEquals("a,b", WidgetLogic.encodeScenes(listOf("a", "b")))
        assertEquals(listOf("a", "b"), WidgetLogic.decodeScenes("a,b"))
        assertNull(WidgetLogic.decodeScenes(null))
        assertEquals(emptyList<String>(), WidgetLogic.decodeScenes(""))
    }

    @Test
    fun toggleLimitsToFour() {
        var sel = emptyList<String>()
        listOf("a", "b", "c", "d", "e").forEach { sel = WidgetLogic.toggle(sel, it) }
        assertEquals(listOf("a", "b", "c", "d"), sel)
        assertEquals(listOf("b", "c", "d"), WidgetLogic.toggle(sel, "a"))
    }

    @Test
    fun narrowWidgetHasOneSlot() {
        assertEquals(1, WidgetLogic.sceneSlots(110))
        assertEquals(4, WidgetLogic.sceneSlots(280))
    }
}

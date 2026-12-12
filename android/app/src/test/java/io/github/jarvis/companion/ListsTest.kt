package io.github.jarvis.companion

import io.github.jarvis.companion.data.ListItem
import io.github.jarvis.companion.data.ListsLogic
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ListsTest {
    private fun item(id: Int, done: Boolean = false) = ListItem(id, "t$id", done, "Alice", if (done) "Bob" else "")

    @Test
    fun parsesDetail() {
        val d = ListsLogic.parseDetail(
            JSONObject(
                """{"id":"s3","name":"Trip","emoji":"🧳","archived":false,"shared":true,"mine":false,"owner_name":"Bob","count":2,"done":1,
                "items":[{"id":1,"text":"tent","done":true,"added_by_name":"Bob","done_by_name":"Alice"},{"id":2,"text":"stove","done":false}]}""",
            ),
        )
        assertEquals("s3", d.summary.id)
        assertEquals("🧳 Trip", d.summary.title)
        assertTrue(d.summary.shared)
        assertFalse(d.summary.mine)
        assertEquals(1, d.summary.open)
        assertEquals(listOf("tent", "stove"), d.items.map { it.text })
        assertTrue(d.items[0].done)
        assertEquals("", d.items[1].doneByName)
    }

    @Test
    fun moveClampsAndKeepsOthers() {
        val l = listOf(item(1), item(2), item(3))
        assertEquals(listOf(2, 1, 3), ListsLogic.move(l, 2, -1).map { it.id })
        assertEquals(listOf(1, 3, 2), ListsLogic.move(l, 2, 1).map { it.id })
        assertEquals(l, ListsLogic.move(l, 1, -1)) // already first
        assertEquals(l, ListsLogic.move(l, 3, 1)) // already last
        assertEquals(l, ListsLogic.move(l, 99, 1)) // unknown id
    }

    @Test
    fun tickRemoveAndCounts() {
        val l = listOf(item(1), item(2))
        val ticked = ListsLogic.withDone(l, 2, true)
        assertEquals(listOf(false, true), ticked.map { it.done })
        val s = ListsLogic.parseSummary(JSONObject("""{"id":"l1","name":"X","count":2,"done":0}"""))
        assertEquals(1, ListsLogic.withCounts(s, ticked).done)
        assertEquals(listOf(2), ListsLogic.without(l, 1).map { it.id })
        assertEquals(1, ListsLogic.withCounts(s, ListsLogic.without(l, 1)).count)
    }

    @Test
    fun bylineOnlyForSharedLists() {
        assertEquals("", ListsLogic.byline(false, item(1, true)))
        assertEquals("Alice", ListsLogic.byline(true, item(1)))
        assertEquals("Alice → Bob", ListsLogic.byline(true, item(1, true)))
    }

    @Test
    fun sectionFollowsServerFeature() {
        assertTrue(Sections.available(MorePage.LISTS, null, true))
        assertTrue(Sections.available(MorePage.LISTS, mapOf("lists" to true), true))
        assertFalse(Sections.available(MorePage.LISTS, mapOf("notes" to true), true))
        assertTrue(Sections.byId(MorePage.LISTS) != null)
        assertTrue(Sections.titleRes(MorePage.LISTS) != null)
    }

    @Test
    fun queuedItemEditsAndDeletesShowInTheList() {
        val d = ListsLogic.parseDetail(JSONObject("""{"id":"l1","name":"Groceries","items":[{"id":1,"text":"a","done":false},{"id":2,"text":"b","done":false}]}"""))
        val ops = listOf(
            JSONObject("""{"op":"delete","ref":"l1","item_id":1}"""),
            JSONObject("""{"op":"text","ref":"l1","item_id":2,"text":"b2"}"""),
            JSONObject("""{"op":"delete","ref":"other","item_id":2}"""),
        )
        val out = ListsLogic.withPending(d, ops)
        assertEquals(listOf(2), out.items.map { it.id })
        assertEquals("b2", out.items.single().text)
    }

    @Test
    fun queuedStructureEditsShowInTheListAndOverview() {
        val d = ListsLogic.parseDetail(JSONObject("""{"id":"l1","name":"Old","items":[{"id":1,"text":"a"},{"id":2,"text":"b"},{"id":3,"text":"c"}]}"""))
        val ops = listOf(
            JSONObject("""{"op":"order","ref":"l1","items":[3,1]}"""),
            JSONObject("""{"op":"rename","ref":"l1","name":"New"}"""),
            JSONObject("""{"op":"share","ref":"l1","on":true}"""),
            JSONObject("""{"op":"rename","ref":"other","name":"Nope"}"""),
        )
        val out = ListsLogic.withPending(d, ops)
        assertEquals(listOf(3, 1, 2), out.items.map { it.id })
        assertEquals("New", out.summary.name)
        assertTrue(out.summary.shared)
        val ov = ListsLogic.withPendingOverview(listOf(d.summary, d.summary.copy(id = "l2")), ops + JSONObject("""{"op":"archive","ref":"l2","on":true}"""))
        assertEquals(listOf("l1"), ov.map { it.id })
        assertEquals("New", ov.single().name)
    }
}

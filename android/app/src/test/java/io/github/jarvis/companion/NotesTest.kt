package io.github.jarvis.companion

import io.github.jarvis.companion.data.IdeaItem
import io.github.jarvis.companion.data.LearnedItem
import io.github.jarvis.companion.data.NotesLogic
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NotesTest {
    private fun note(id: Int, pinned: Boolean = false, tags: List<String> = emptyList()) =
        NotesLogic.parse(
            JSONObject("""{"id":$id,"text":"t$id","tags":${tags.joinToString(",", "[", "]") { "\"$it\"" }},"pinned":$pinned,"kind":"note","day":"2026-03-04"}"""),
        )

    @Test
    fun parsesNote() {
        val n = note(3, true, listOf("a"))
        assertEquals(3, n.id)
        assertTrue(n.pinned)
        assertEquals(listOf("a"), n.tags)
        assertFalse(n.isJournal)
    }

    @Test
    fun pinReordersPinnedFirstThenNewest() {
        val list = listOf(note(3), note(2), note(1))
        assertEquals(listOf(1, 3, 2), NotesLogic.withPin(list, 1, true).map { it.id })
        assertEquals(listOf(3, 2, 1), NotesLogic.withPin(NotesLogic.withPin(list, 1, true), 1, false).map { it.id })
    }

    @Test
    fun tagsMostUsedFirst() {
        val list = listOf(note(1, tags = listOf("b", "a")), note(2, tags = listOf("b")), note(3, tags = listOf("c")))
        assertEquals(listOf("b", "a", "c"), NotesLogic.tags(list))
    }

    @Test
    fun notesPageFollowsFeatureFlag() {
        assertTrue(Sections.available(MorePage.NOTES, null, false))
        assertTrue(Sections.available(MorePage.NOTES, mapOf("notes" to true), false))
        assertFalse(Sections.available(MorePage.NOTES, mapOf("notes" to false), false))
    }

    @Test
    fun parsesIdeasAndLearned() {
        val ideas = NotesLogic.parseIdeas(org.json.JSONArray("""[{"id":"ab12","text":"dark mode","ts":"2026-12-11 14:03"}]"""))
        assertEquals(IdeaItem("ab12", "dark mode", "2026-12-11 14:03"), ideas.single())
        val learned = NotesLogic.parseLearned(org.json.JSONArray("""[{"id":"c3","text":"Likes tea","date":"2026-12-01"}]"""))
        assertEquals(LearnedItem("c3", "Likes tea", "2026-12-01"), learned.single())
        assertTrue(NotesLogic.parseIdeas(null).isEmpty())
    }

    @Test
    fun queuedEditsAreLaidOverTheNotes() {
        val notes = listOf(
            io.github.jarvis.companion.data.Note(3, "c", emptyList(), false, "note", "2026-12-01"),
            io.github.jarvis.companion.data.Note(2, "b", emptyList(), false, "note", "2026-12-01"),
            io.github.jarvis.companion.data.Note(1, "a", emptyList(), false, "note", "2026-12-01"),
        )
        val edits = listOf(
            JSONObject("""{"op":"pin","id":1,"pinned":true}"""),
            JSONObject("""{"op":"edit","id":2,"text":"b2"}"""),
            JSONObject("""{"op":"delete","id":3}"""),
        )
        val out = NotesLogic.applyEdits(notes, edits)
        assertEquals(listOf(1, 2), out.map { it.id })
        assertTrue(out[0].pinned)
        assertEquals("b2", out[1].text)
        assertEquals(notes, NotesLogic.applyEdits(notes, emptyList()))
    }
}

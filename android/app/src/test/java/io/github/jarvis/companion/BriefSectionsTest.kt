package io.github.jarvis.companion

import io.github.jarvis.companion.data.BriefLogic
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BriefSectionsTest {
    private val sectioned = """
        {"leads":[],"context":"Tuesday: two things matter","switches":{"todos":true},
         "sections":[
           {"key":"weather","title":"Weather","heading":"Weather","icon":"weather","lines":["Rain from noon"],"priority":2,"why":""},
           {"key":"mail","title":"Mail","heading":"Mail","icon":"mail","lines":[],"priority":3,"why":""},
           {"key":"todos","title":"To-dos","heading":"To-dos","icon":"check","lines":["a","b","c","d"],"priority":1,"why":"",
            "items":[{"id":7,"text":"Pay rent","due":"2026-12-12","priority":1,"project":"Home","overdue":true},
                     {"id":8,"text":"Call","due":null,"priority":0,"project":null,"overdue":false}]}],
         "card_sections":[{"key":"weather","heading":"Old","lines":["x"],"why":""}]}
    """

    @Test fun parsesNewFields() {
        val h = BriefLogic.parse(sectioned)
        assertEquals("Tuesday: two things matter", h.context)
        assertEquals("weather", h.sections[0].icon)
        assertEquals(2, h.sections[2].items.size)
        assertEquals(7, h.sections[2].items[0].id)
        assertTrue(h.sections[2].items[0].overdue)
        assertEquals(null, h.sections[2].items[1].due)
        assertEquals(mapOf("todos" to true), h.switches)
    }

    @Test fun oldServerFallsBack() {
        val old = """{"leads":[{"text":"Go","kind":"one"}],"sections":[{"key":"mail","heading":"Mail","lines":["1 new"],"why":"w"}]}"""
        val h = BriefLogic.parse(old)
        assertEquals("", h.context)
        assertEquals("Mail", h.sections[0].heading)
        assertEquals("", h.sections[0].icon)
        assertTrue(h.switches.isEmpty())
        // only card_sections present (sections empty)
        val h2 = BriefLogic.parse("""{"sections":[],"card_sections":[{"key":"mail","heading":"Mail","lines":["1"],"why":""}]}""")
        assertEquals(1, h2.sections.size)
    }

    @Test fun visibleKeepsOrderDropsEmptyAndCapsLines() {
        val v = BriefLogic.visible(BriefLogic.parse(sectioned))
        assertEquals(listOf("weather", "todos"), v.map { it.key })
        assertEquals(3, v[1].lines.size)
    }

    @Test fun tickRemovesTodoAndEmptiesSection() {
        var h = BriefLogic.parse(sectioned)
        h = BriefLogic.withoutTodo(h, 7)
        assertEquals(listOf(8), h.sections[2].items.map { it.id })
        h = BriefLogic.withoutTodo(h, 8)
        assertTrue(h.sections[2].items.isEmpty())
    }

    @Test fun switchesParseAndRollback() {
        val sw = BriefLogic.parseSwitches("""{"switch_keys":["alerts","money","chat"],"switches":{"alerts":true,"money":true,"chat":false}}""")
        assertEquals(listOf("alerts", "money", "chat"), sw.keys)
        assertFalse(BriefLogic.isOn(sw, "chat"))
        val off = BriefLogic.withSwitch(sw, "money", false)
        assertFalse(BriefLogic.isOn(off, "money"))
        assertTrue(BriefLogic.isOn(BriefLogic.withSwitch(off, "money", true), "money"))
        assertTrue(BriefLogic.parseSwitches("""{"sections":["mail"]}""").keys.isEmpty())
    }

    @Test fun spokenButtonState() {
        assertFalse(BriefLogic.canSpeak(""))
        assertFalse(BriefLogic.canSpeak("  "))
        assertFalse(BriefLogic.canSpeak(null))
        assertTrue(BriefLogic.canSpeak("Good morning."))
    }
}

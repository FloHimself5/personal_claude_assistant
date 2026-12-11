package io.github.jarvis.companion

import io.github.jarvis.companion.data.InterestsLogic
import io.github.jarvis.companion.data.parseToday
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class InterestsTest {
    private val list = JSONObject(
        """{"kinds":[{"key":"team","label":"team / club"},{"key":"show","label":"show / series"}],
        "interests":[
          {"id":1,"name":"Sample Show","kind":"show","kind_label":"show / series","strength":2,"watch_for":["episodes"],"status":"active","muted_until":null,"spoiler":true},
          {"id":2,"name":"Example FC","kind":"team","kind_label":"team / club","strength":3,"watch_for":["matches","results"],"status":"muted","muted_until":"2026-12-20","spoiler":false},
          {"id":3,"name":"Other FC","kind":"team","strength":1,"watch_for":[],"status":"active","spoiler":false}]}""",
    )

    @Test
    fun parsesAndGroupsByKindStrongestFirst() {
        val d = InterestsLogic.parse(list)
        assertEquals(3, d.interests.size)
        assertTrue(d.interests[0].spoiler)
        assertEquals("2026-12-20", d.interests[1].mutedUntil)
        assertNull(d.interests[2].mutedUntil)
        val g = InterestsLogic.grouped(d.interests, d.kinds)
        assertEquals(listOf("team", "show"), g.map { it.first })
        assertEquals(listOf("Example FC", "Other FC"), g[0].second.map { it.name })
        assertTrue(InterestsLogic.muted(d.interests[1]))
    }

    @Test
    fun bodyCleansWatchForAndClampsStrength() {
        val b = InterestsLogic.body("  Band ", null, 9, "gigs, , releases,gigs", true)
        assertEquals("Band", b.getString("name"))
        assertFalse(b.has("kind"))
        assertEquals(3, b.getInt("strength"))
        assertEquals("gigs", b.getJSONArray("watch_for").getString(0))
        assertEquals(2, b.getJSONArray("watch_for").length())
        assertTrue(b.getBoolean("spoiler"))
    }

    @Test
    fun muteDaysCountsTodayAsDayOne() {
        val today = LocalDate.of(2026, 12, 11)
        assertEquals(1, InterestsLogic.muteDays(today, today))
        assertEquals(8, InterestsLogic.muteDays(today.plusDays(7), today))
        assertNull(InterestsLogic.muteDays(today.minusDays(1), today))
        assertNull(InterestsLogic.muteDays(today.plusDays(400), today))
    }

    @Test
    fun spoilerStaysMaskedUntilRevealed() {
        assertEquals("Result available", InterestsLogic.shownTitle("Result available", "Example FC won 2-1", true, false))
        assertEquals("Example FC won 2-1", InterestsLogic.shownTitle("Result available", "Example FC won 2-1", true, true))
        assertEquals("Plain", InterestsLogic.shownTitle("Plain", null, false, false))
        assertTrue(InterestsLogic.hidden(true, false))
        assertFalse(InterestsLogic.hidden(true, true))
        assertFalse(InterestsLogic.hidden(false, false))
    }

    @Test
    fun forYouAndMyDayCarrySpoilerFields() {
        val fy = InterestsLogic.forYou(JSONObject("""{"items":[{"interest_id":2,"interest":"Example FC","kind":"team","type":"result","title":"Result available","spoiler":true,"full_title":"Example FC won 2-1"}]}"""))
        assertTrue(fy[0].spoiler)
        assertEquals("Example FC won 2-1", fy[0].fullTitle)
        val day = parseToday(JSONObject("""{"date":"2026-12-11","items":[{"kind":"interest","title":"Result available","detail":"For you","spoiler":true,"full_title":"Example FC won 2-1"},{"kind":"event","title":"Lunch","detail":""}]}"""))
        assertTrue(day.items[0].spoiler)
        assertEquals("Example FC won 2-1", day.items[0].fullTitle)
        assertFalse(day.items[1].spoiler)
        assertNull(day.items[1].fullTitle)
    }

    @Test
    fun sharedInterestsParseAndShareRules() {
        val s = InterestsLogic.shared(JSONObject("""{"enabled":true,"partner":"Sam","shared":[{"key":"example fc","name":"Example FC","kind":"team"}],"waiting":[{"key":"sample show","name":"Sample Show","kind":"show"}],"declined":[{"key":"jazz","name":"Jazz","kind":"hobby"}]}"""))
        assertEquals("Sam", s.partner)
        assertEquals(listOf("Example FC"), s.shared.map { it.name })
        assertEquals(1, s.declined.size)
        val d = InterestsLogic.parse(JSONObject("""{"kinds":[],"interests":[{"id":1,"name":"Example FC","kind":"team","scope":"us"},{"id":2,"name":"sample show","kind":"show"},{"id":3,"name":"Other","kind":"hobby"}]}"""))
        assertEquals("us", d.interests[0].scope)
        assertEquals("me", d.interests[2].scope)
        assertFalse(InterestsLogic.canShare(d.interests[0], s)) // already shared
        assertFalse(InterestsLogic.canShare(d.interests[1], s)) // already waiting
        assertTrue(InterestsLogic.canShare(d.interests[2], s))
        assertFalse(InterestsLogic.canShare(d.interests[2], s.copy(enabled = false)))
    }
}

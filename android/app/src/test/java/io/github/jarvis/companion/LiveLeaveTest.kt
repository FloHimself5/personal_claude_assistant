package io.github.jarvis.companion

import io.github.jarvis.companion.data.ChatItem
import io.github.jarvis.companion.data.ChatRows
import io.github.jarvis.companion.data.LiveRules
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.MoneyDates
import io.github.jarvis.companion.data.Notice
import io.github.jarvis.companion.data.NoticeJob
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.files.AutoOpen
import io.github.jarvis.companion.files.FileKinds
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId

class LiveLeaveTest {
    private val zone = ZoneId.of("Europe/Berlin")
    private fun live(depart: String = "2026-12-11T08:12:00+01:00", delay: String = "0", state: String = "active") = JSONObject(
        """{"id":"leave:e1","state":"$state","title":"Dentist","depart_at":"$depart","starts_at":"2026-12-11T07:42:00+01:00",
        "ride_at":"2026-12-11T08:21:00+01:00","line":"S6","from":"Home Stop","delay_min":$delay,"arrive_at":"2026-12-11T08:55:00+01:00",
        "dest":{"name":"Center","lat":51.2,"lon":6.8}}""",
    ).let { LiveRules.parse(it)!! }

    @Test
    fun headlineShowsLeaveRideAndStop() {
        assertEquals("Leave 8:12 · S6 8:21 from Home Stop", LiveRules.headline(live(), "Leave", "from", zone))
    }

    @Test
    fun onTimeDelayAndUnknown() {
        assertEquals(true, LiveRules.onTime(live(delay = "0")))
        assertEquals(false, LiveRules.onTime(live(delay = "4")))
        val o = LiveRules.parse(JSONObject("""{"id":"x","depart_at":"2026-12-11T08:12:00+01:00","delay_min":null}"""))!!
        assertNull(LiveRules.onTime(o))
    }

    @Test
    fun progressRunsFromWindowStartToDeparture() {
        val l = live()
        assertEquals(0, LiveRules.progress(l, l.startsAt - 5_000))
        assertEquals(50, LiveRules.progress(l, l.startsAt + 15 * 60_000))
        assertEquals(100, LiveRules.progress(l, l.departAt + 60_000))
        assertEquals(15, LiveRules.minutesLeft(l, l.departAt - 14 * 60_000 - 1))
    }

    @Test
    fun soundOnlyForFirstPostOrMoreThanThreeMinutes() {
        val a = live()
        assertTrue(LiveRules.soundOn(null, a)) // first post
        assertFalse(LiveRules.soundOn(a, a)) // nothing changed
        assertFalse(LiveRules.soundOn(a, live(depart = "2026-12-11T08:15:00+01:00"))) // exactly 3 min: silent
        assertTrue(LiveRules.soundOn(a, live(depart = "2026-12-11T08:16:00+01:00"))) // 4 min later
        assertTrue(LiveRules.soundOn(a, live(depart = "2026-12-11T08:07:00+01:00"))) // 5 min earlier
        assertTrue(LiveRules.soundOn(a, live(delay = "6"))) // delay jumped
        assertFalse(LiveRules.soundOn(a, live(delay = "2")))
    }

    @Test
    fun visibleOnlyWhileActiveBeforeDepartureAndNotSkipped() {
        val l = live()
        assertTrue(LiveRules.visible(l, l.departAt - 1, emptySet()))
        assertFalse(LiveRules.visible(l, l.departAt, emptySet()))
        assertFalse(LiveRules.visible(l, l.departAt - 1, setOf("leave:e1")))
        assertFalse(LiveRules.visible(live(state = "done"), l.departAt - 1, emptySet()))
        assertFalse(LiveRules.visible(null, 0, emptySet()))
    }

    @Test
    fun navigateUsesCoordinatesThenName() {
        assertEquals("google.navigation:q=51.2,6.8", LiveRules.navigateUri(live()))
        val named = LiveRules.parse(JSONObject("""{"id":"x","depart_at":"2026-12-11T08:12:00+01:00","dest":{"name":"Main St 1"}}"""))!!
        assertEquals("google.navigation:q=Main+St+1", LiveRules.navigateUri(named))
        assertNull(LiveRules.navigateUri(LiveRules.parse(JSONObject("""{"id":"x","depart_at":"2026-12-11T08:12:00+01:00"}"""))!!))
    }

    @Test
    fun messageCarriesTheLivePayload() {
        val m = parseMessage(JSONObject("""{"id":"3","role":"assistant","text":"Leave 8:12","kind":"time_critical","tier":"act_now","open":"route",
            "live":{"id":"leave:e1","state":"active","depart_at":"2026-12-11T08:12:00+01:00"}}"""))
        assertNotNull(m.notice.live)
        assertTrue(ChatRows.hidden(m))
        assertTrue(ChatRows.collapse(listOf(m)).isEmpty())
    }

    // ---- chat rows (Q07) ----

    private fun job(id: String, state: String, done: Boolean = false, mid: String) = Message(
        mid, "assistant", "agent: $state", 1.0, importance = "low",
        notice = Notice("progress", "whenever", "task:$id", "agent", state, NoticeJob(id, "agent", state, 3, done)),
    )

    private fun plain(id: String, text: String = "hi", role: String = "assistant") = Message(id, role, text, 1.0)

    @Test
    fun progressLinesCollapseIntoOneRowPerJob() {
        val items = ChatRows.collapse(
            listOf(plain("1"), job("a", "reading", mid = "2"), job("b", "searching", mid = "3"), job("a", "writing", mid = "4"), job("a", "done", true, "5"), plain("6")),
        )
        assertEquals(4, items.size)
        val a = items[1] as ChatItem.JobRow
        assertEquals("job:a", a.key)
        assertEquals("done", a.state); assertTrue(a.done)
        assertEquals(listOf("agent: reading", "agent: writing", "agent: done"), a.lines)
        assertEquals(listOf("2", "4", "5"), a.messageIds)
        assertEquals("job:b", (items[2] as ChatItem.JobRow).key)
        assertEquals(1, ChatRows.indexOf(items, "5"))
        assertEquals(3, ChatRows.indexOf(items, "6"))
    }

    @Test
    fun legacyBracketLinesFoldPerAgentAndOrdinaryMessagesStay() {
        fun legacy(id: String, text: String) = Message(id, "assistant", text, 1.0, importance = "low")
        val items = ChatRows.collapse(listOf(legacy("1", "[mail · searching] reading inbox"), plain("2", "[mail · abc] a result"), legacy("3", "[mail · done] sorted 12")))
        assertEquals(2, items.size)
        val row = items[0] as ChatItem.JobRow
        assertEquals("agent:mail", row.key); assertTrue(row.done)
        assertEquals(listOf("reading inbox", "sorted 12"), row.lines)
        assertTrue(items[1] is ChatItem.Single)
    }

    @Test
    fun userMessagesAreNeverFolded() {
        val u = Message("1", "user", "[mail · x] hi", 1.0, importance = "low")
        assertTrue(ChatRows.collapse(listOf(u)).single() is ChatItem.Single)
    }

    // ---- files that open on the phone ----

    @Test
    fun autoOpenSizeRule() {
        val mb = 1024L * 1024
        assertEquals(AutoOpen.NONE, FileKinds.autoOpen(false, 1, 20.0))
        assertEquals(AutoOpen.OPEN, FileKinds.autoOpen(true, 20 * mb, 20.0)) // exactly the limit opens
        assertEquals(AutoOpen.ASK, FileKinds.autoOpen(true, 45 * mb, 20.0))
        assertEquals(AutoOpen.OPEN, FileKinds.autoOpen(true, 0, 20.0))
        assertEquals("45 MB", FileKinds.sizeLabel(45 * mb))
        assertEquals("800 KB", FileKinds.sizeLabel(800 * 1024L))
    }

    @Test
    fun fileRefParsesAutoOpenFlags() {
        val m = parseMessage(JSONObject("""{"id":"1","role":"assistant","text":"x","files":[{"name":"a.pdf","size":10,"url":"/f","auto_open":true,"auto_open_max_mb":12}]}"""))
        val f = m.files.single()
        assertTrue(f.autoOpen); assertEquals(12.0, f.autoOpenMaxMb, 0.0)
        val plainFile = parseMessage(JSONObject("""{"id":"1","role":"assistant","text":"x","files":[{"name":"a.pdf","size":10}]}""")).files.single()
        assertFalse(plainFile.autoOpen)
    }

    // ---- money date (Q01) ----

    @Test
    fun moneyDatePickerRoundTrips() {
        val ms = MoneyDates.toPickerMillis("2026-12-11")!!
        assertEquals("2026-12-11", MoneyDates.fromPickerMillis(ms))
        assertNull(MoneyDates.toPickerMillis("nope"))
        val d = java.time.LocalDate.of(2026, 1, 1)
        assertEquals("2025-12-31", MoneyDates.yesterday(d)); assertEquals("2026-01-01", MoneyDates.today(d))
    }
}

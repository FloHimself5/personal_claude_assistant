package io.github.jarvis.companion

import io.github.jarvis.companion.connections.CalLogic
import io.github.jarvis.companion.connections.CalWindow
import io.github.jarvis.companion.connections.Chip
import io.github.jarvis.companion.connections.Coach
import io.github.jarvis.companion.connections.CommandDispatch
import io.github.jarvis.companion.connections.ConnLogic
import io.github.jarvis.companion.connections.DeviceCal
import io.github.jarvis.companion.R
import io.github.jarvis.companion.connections.HueLogic
import io.github.jarvis.companion.connections.MailProviders
import io.github.jarvis.companion.connections.Onboarding
import io.github.jarvis.companion.connections.SeenIds
import io.github.jarvis.companion.location.TrackMode
import io.github.jarvis.companion.location.TrackModes
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId
import java.time.ZonedDateTime

class ConnectionsLogicTest {
    private val berlin = ZoneId.of("Europe/Berlin")
    private val now = ZonedDateTime.of(2026, 12, 14, 12, 0, 0, 0, berlin).toInstant().toEpochMilli()
    private fun ms(d: Int, h: Int) = ZonedDateTime.of(2026, 12, d, h, 0, 0, 0, berlin).toInstant().toEpochMilli()

    @Test
    fun noCalendarIsSharedByDefaultAndNewOnesStayOff() {
        val all = listOf(DeviceCal("1", "Work", "#fff", "a"), DeviceCal("2", "Family", "#000", "b"))
        assertTrue(CalLogic.shared(all, emptySet()).isEmpty())
        val picked = setOf("1")
        assertEquals(listOf("1"), CalLogic.shared(all, picked).map { it.id })
        val withNew = all + DeviceCal("3", "New", "#123", "c")
        assertEquals(listOf("1"), CalLogic.shared(withNew, picked).map { it.id })
    }

    @Test
    fun removedListsCalendarsNoLongerShared() {
        val now = listOf(DeviceCal("1", "Work", "", ""))
        assertEquals(listOf("2", "3"), CalLogic.removed(setOf("1", "3", "2"), now))
    }

    @Test
    fun windowDefaultsAndSnapping() {
        assertEquals(CalWindow(1, 30), CalWindow.DEFAULT)
        assertEquals(CalWindow(1, 30), CalWindow.of(null, null))
        assertEquals(CalWindow(7, 90), CalWindow.of(7, 90))
        assertEquals(CalWindow(1, 30), CalWindow.of(5, 365)) // not an allowed choice: back to the default
        assertEquals(listOf(0, 1, 7), CalWindow.PAST)
        assertEquals(listOf(7, 30, 90), CalWindow.FUTURE)
    }

    @Test
    fun windowFiltersEvents() {
        val w = CalWindow(1, 7)
        assertTrue(w.overlaps(ms(14, 9), ms(14, 10), now, berlin)) // today
        assertTrue(w.overlaps(ms(13, 9), ms(13, 10), now, berlin)) // yesterday is inside past=1
        assertFalse(w.overlaps(ms(12, 9), ms(12, 10), now, berlin)) // two days ago
        assertTrue(w.overlaps(ms(21, 9), ms(21, 10), now, berlin)) // day +7 is the last day
        assertFalse(w.overlaps(ms(22, 0), ms(22, 1), now, berlin)) // day +8
        assertTrue(w.overlaps(ms(12, 20), ms(13, 2), now, berlin)) // started before, runs into the window
        assertFalse(CalWindow(0, 7).overlaps(ms(13, 9), ms(13, 10), now, berlin))
    }

    @Test
    fun allDayEventsAreDatesWithExclusiveEnd() {
        val utcDay = ZonedDateTime.of(2026, 12, 15, 0, 0, 0, 0, ZoneId.of("UTC")).toInstant().toEpochMilli()
        val (s, e) = CalLogic.times(utcDay, utcDay + 86_400_000, true, berlin)
        assertEquals("2026-12-15", s)
        assertEquals("2026-12-16", e)
        val (ts, _) = CalLogic.times(ms(14, 9), ms(14, 10), false, berlin)
        assertEquals("2026-12-14T09:00+01:00", ts)
    }

    @Test
    fun parseMsHandlesOffsetLocalAndDate() {
        assertEquals(ms(14, 9), CalLogic.parseMs("2026-12-14T09:00:00+01:00", berlin))
        assertEquals(ms(14, 9), CalLogic.parseMs("2026-12-14T09:00:00", berlin))
        assertEquals(ms(14, 0), CalLogic.parseMs("2026-12-14", berlin))
    }

    @Test
    fun syncBodyCarriesWindowAndRemoved() {
        val b = CalLogic.syncBody(org.json.JSONArray(), CalWindow(0, 90), listOf("9"))
        assertEquals(0, b.getJSONObject("window").getInt("past_days"))
        assertEquals(90, b.getJSONObject("window").getInt("future_days"))
        assertEquals("9", b.getJSONArray("removed").getString(0))
    }

    @Test
    fun commandsRunAndUnknownOnesAckAnError() = runBlocking {
        val handlers = mapOf<String, suspend (JSONObject) -> JSONObject>(
            "media.control" to { p -> JSONObject().put("ok", true).put("action", p.getString("action")) },
            "boom" to { _ -> error("kaputt") },
        )
        val ok = CommandDispatch.run(CommandDispatch.parse(JSONObject("""{"id":"a","type":"media.control","payload":{"action":"pause"}}"""))!!, handlers)
        assertTrue(ok.getBoolean("ok")); assertEquals("pause", ok.getString("action"))
        val unknown = CommandDispatch.run(CommandDispatch.parse(JSONObject("""{"id":"b","type":"nope"}"""))!!, handlers)
        assertFalse(unknown.getBoolean("ok")); assertTrue(unknown.getString("error").contains("nope"))
        val failed = CommandDispatch.run(CommandDispatch.parse(JSONObject("""{"id":"c","type":"boom"}"""))!!, handlers)
        assertFalse(failed.getBoolean("ok")); assertEquals("kaputt", failed.getString("error"))
    }

    @Test
    fun commandParsingNeedsIdAndType() {
        assertEquals(null, CommandDispatch.parse(JSONObject("""{"type":"x"}""")))
        assertEquals(null, CommandDispatch.parse(JSONObject("""{"id":"x"}""")))
        val list = CommandDispatch.parseList(JSONObject("""{"commands":[{"id":"1","type":"a","payload":{}},{"bad":1}]}"""))
        assertEquals(listOf("1"), list.map { it.id })
    }

    @Test
    fun eachCommandIdRunsOnce() {
        val seen = SeenIds(max = 2)
        assertTrue(seen.firstTime("a")); assertFalse(seen.firstTime("a"))
        seen.forget("a"); assertTrue(seen.firstTime("a"))
        seen.firstTime("b"); seen.firstTime("c") // evicts the oldest
        assertTrue(seen.firstTime("a"))
    }

    @Test
    fun chipsFromServerStateAndPermission() {
        val st = ConnLogic.parse(JSONObject("""{"connections":{"calendar":{"state":"on","last_sent_summary":"08:02, 14 events","settings":{}},
            "driving":{"state":"basic","source":"osrm","settings":{"live_traffic":false}},"mail":{"state":"off","settings":{}}}}"""))
        assertEquals(Chip.ON, st.getValue("calendar").chip())
        assertEquals(Chip.NEEDS_ACTION, st.getValue("calendar").chip(permissionOk = false))
        assertEquals(Chip.OFF, st.getValue("mail").chip(permissionOk = false))
        assertEquals(Chip.BASIC, st.getValue("driving").chip())
        assertEquals("estimate", ConnLogic.drivingNote(st["driving"]))
        assertEquals(null, ConnLogic.drivingNote(st["mail"]))
    }

    @Test
    fun coachStepsTickOffAndSkipRestrictedBelowAndroid13() {
        val s33 = Coach.steps(34, "samsung", openedInfo = true, allowed = false, listenerOn = false)
        assertEquals(listOf(true, false, false), s33.map { it.done })
        assertEquals(R.string.cs_coach_hint_samsung, s33[0].hintRes)
        assertEquals(R.string.cs_coach_hint_generic, Coach.brandHint("acme"))
        assertEquals(1, Coach.steps(31, "google", false, false, false).size)
        assertTrue(Coach.complete(Coach.steps(34, "google", false, false, listenerOn = true)))
    }

    @Test
    fun mailBodyAndValidation() {
        val other = MailProviders.byId("other")!!
        assertFalse(MailProviders.valid(other, "a@x.de", "pw", ""))
        val b = MailProviders.body(other, " alex@example.com ", "ab cd", "imap.example.com", "")
        assertEquals("abcd", b.getString("app_password")); assertEquals(993, b.getInt("port"))
        assertFalse(MailProviders.body(MailProviders.byId("gmail")!!, "a", "b", "", "").has("host"))
        assertTrue(MailProviders.ALL.all { it.id == "other" || it.link != null })
    }

    @Test
    fun onboardingRunsOnlyTickedAndMissing() {
        assertEquals(listOf("health", "location"), Onboarding.toConnect(setOf("health", "location", "calendar"), setOf("calendar")))
        assertEquals(R.string.ob_connect_n, Onboarding.buttonLabelRes(3))
        assertEquals(R.string.ob_continue, Onboarding.buttonLabelRes(0))
    }

    @Test
    fun hueTextShowsCountdown() {
        val say = { id: Int, args: Array<out Any> -> "$id:" + args.joinToString(",") }
        assertEquals("${R.string.cs_hue_waiting}:22", HueLogic.text("waiting_button", 22, null, say))
        assertEquals("${R.string.cs_hue_failed_err}:boom", HueLogic.text("failed", 0, "boom", say))
        assertEquals("${R.string.cs_hue_failed}:", HueLogic.text("failed", 0, null, say))
        assertTrue(HueLogic.finished("timeout")); assertFalse(HueLogic.finished("searching"))
    }

    @Test
    fun locationDefaultsToZonesOnlyUnlessAlreadyShared() {
        assertEquals(TrackMode.ZONES, TrackModes.initial(null, usedBefore = false))
        assertEquals(TrackMode.SIGNIFICANT, TrackModes.initial(null, usedBefore = true)) // upgrade keeps coordinates
        assertEquals(TrackMode.MOVE, TrackModes.initial("MOVE", usedBefore = false))
        assertFalse(TrackMode.ZONES in TrackModes.FULL)
    }
}

class PhoneRingLogicTest {
    private fun p(json: String) = org.json.JSONObject(json)
    private val l = io.github.jarvis.companion.connections.RingLogic
    private val ring = io.github.jarvis.companion.connections.RingDecision.Ring::class.java

    @org.junit.Test fun ringsForOwnWithoutDevice() {
        val d = l.decide(p("""{"seconds":60,"by":"self"}"""), "Pixel", false)
        org.junit.Assert.assertEquals(io.github.jarvis.companion.connections.RingDecision.Ring(60), d)
    }

    @org.junit.Test fun deviceNameMustMatch() {
        org.junit.Assert.assertTrue(ring.isInstance(l.decide(p("""{"device":"pixel"}"""), "Pixel", false)))
        org.junit.Assert.assertFalse(ring.isInstance(l.decide(p("""{"device":"Tablet"}"""), "Pixel", false)))
    }

    @org.junit.Test fun othersNeedTheSetting() {
        org.junit.Assert.assertFalse(ring.isInstance(l.decide(p("""{"by":"other"}"""), "Pixel", false)))
        org.junit.Assert.assertTrue(ring.isInstance(l.decide(p("""{"by":"other"}"""), "Pixel", true)))
    }

    @org.junit.Test fun secondsAreClamped() {
        org.junit.Assert.assertEquals(io.github.jarvis.companion.connections.RingDecision.Ring(120), l.decide(p("""{"seconds":99999}"""), null, false))
        org.junit.Assert.assertEquals(io.github.jarvis.companion.connections.RingDecision.Ring(5), l.decide(p("""{"seconds":-3}"""), null, false))
    }

    @org.junit.Test fun stopTargeting() {
        org.junit.Assert.assertTrue(l.stopApplies(p("{}"), "Pixel"))
        org.junit.Assert.assertFalse(l.stopApplies(p("""{"device":"Tablet"}"""), "Pixel"))
    }
}

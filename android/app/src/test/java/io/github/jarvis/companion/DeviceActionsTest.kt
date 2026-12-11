package io.github.jarvis.companion

import io.github.jarvis.companion.device.DeviceAction
import io.github.jarvis.companion.device.DeviceActions
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DeviceActionsTest {
    private fun data(json: String) = JSONObject(json)

    @Test fun timerPayloadParsesAndMapsToAlarmClockExtras() {
        val req = DeviceActions.parse(
            data("""{"auto":true,"actions":[{"type":"set_timer","seconds":600,"label":"pasta","summary":"⏱ 10 min · pasta · ends 18:42"}]}"""),
        )!!
        assertTrue(req.auto)
        val t = req.actions.single() as DeviceAction.Timer
        assertEquals(600, t.seconds)
        assertEquals("⏱ 10 min · pasta · ends 18:42", t.summary)
        val (action, extras) = DeviceActions.intentSpec(t)
        assertEquals("android.intent.action.SET_TIMER", action)
        assertEquals(600, extras[DeviceActions.EXTRA_LENGTH])
        assertEquals("pasta", extras[DeviceActions.EXTRA_MESSAGE])
        assertEquals(true, extras[DeviceActions.EXTRA_SKIP_UI])
    }

    @Test fun alarmUsesCalendarDayNumbers() {
        val req = DeviceActions.parse(
            data("""{"auto":false,"confirm_label":"Set 07:30","actions":[{"type":"set_alarm","hour":7,"minute":30,"days":["mon","fri"],"label":""}]}"""),
        )!!
        assertFalse(req.auto)
        assertEquals("Set 07:30", req.confirmLabel)
        val a = req.actions.single() as DeviceAction.Alarm
        assertEquals(listOf(2, 6), a.days) // Calendar.MONDAY = 2, FRIDAY = 6
        assertEquals("⏰ 07:30", a.summary)
        val (action, extras) = DeviceActions.intentSpec(a)
        assertEquals("android.intent.action.SET_ALARM", action)
        assertEquals(7, extras[DeviceActions.EXTRA_HOUR])
        assertEquals(30, extras[DeviceActions.EXTRA_MINUTES])
        assertEquals(arrayListOf(2, 6), extras[DeviceActions.EXTRA_DAYS])
        assertFalse(extras.containsKey(DeviceActions.EXTRA_MESSAGE)) // blank label: none
    }

    @Test fun badOrUnknownActionsAreDropped() {
        assertNull(DeviceActions.parse(data("""{"actions":[{"type":"set_timer","seconds":0}]}""")))
        assertNull(DeviceActions.parse(data("""{"actions":[{"type":"set_alarm","hour":25,"minute":0}]}""")))
        assertNull(DeviceActions.parse(data("""{"actions":[{"type":"open_app"}]}""")))
        assertNull(DeviceActions.parse(null))
        val mixed = DeviceActions.parse(data("""{"actions":[{"type":"open_app"},{"type":"set_timer","seconds":60}]}"""))
        assertNotNull(mixed)
        assertEquals(1, mixed!!.actions.size)
        assertTrue(mixed.auto) // default: run at once
    }

    @Test fun openAppIsWhitelistedAndBuildsSpotifyViewIntent() {
        val req = DeviceActions.parse(
            data("""{"actions":[{"type":"open_app","app":"spotify","package":"evil.app","uri":"spotify:playlist:abc123","summary":"Open Spotify"}]}"""),
        )!!
        val a = req.actions.single() as DeviceAction.OpenApp
        assertEquals("com.spotify.music", a.packageName) // server's package is ignored
        val (action, extras) = DeviceActions.intentSpec(a)
        assertEquals("android.intent.action.VIEW", action)
        assertEquals("spotify:playlist:abc123", extras[DeviceActions.EXTRA_DATA])
        assertEquals("com.spotify.music", extras[DeviceActions.EXTRA_PACKAGE])
        val plain = DeviceActions.parse(data("""{"actions":[{"type":"open_app","app":"spotify"}]}"""))!!.actions.single()
        assertEquals("", DeviceActions.intentSpec(plain).first) // launch intent
        assertNull(DeviceActions.parse(data("""{"actions":[{"type":"open_app","app":"bank"}]}""")))
        assertNull(DeviceActions.parse(data("""{"actions":[{"type":"open_app","app":"spotify","uri":"https://evil.example"}]}""")))
    }

    @Test fun onlyFreshMessagesRun() {
        val now = 1_000_000_000L
        assertTrue(DeviceActions.fresh(now / 1000.0 - 5, now))
        assertFalse(DeviceActions.fresh(now / 1000.0 - 3600, now)) // an old card from history
        assertFalse(DeviceActions.fresh(now / 1000.0 + 3600, now)) // clock far off
    }
}

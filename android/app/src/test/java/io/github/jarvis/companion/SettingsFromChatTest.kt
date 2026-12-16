package io.github.jarvis.companion

import io.github.jarvis.companion.settings.AppSettings
import io.github.jarvis.companion.settings.SettingsBackend
import io.github.jarvis.companion.ui.EntryPoints
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.NavTarget
import io.github.jarvis.companion.ui.Sections
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SettingsFromChatTest {
    private class MapBackend : SettingsBackend {
        val values = mutableMapOf<String, Any>("voice.autoplay" to true, "theme.mode" to "system")
        override fun get(key: String): Any? = values[key]
        override fun set(key: String, value: Any) { values[key] = value }
    }

    private fun set(b: SettingsBackend, key: String, value: Any) =
        AppSettings.set(JSONObject().put("key", key).put("value", value), b)

    @Test fun appliesAllowListedSettingsAndAcksTheNewValue() {
        val b = MapBackend()
        val ack = set(b, "voice.autoplay", false)
        assertTrue(ack.getBoolean("ok"))
        assertEquals(false, ack.get("value"))
        assertEquals(true, ack.get("old"))
        assertEquals(false, b.values["voice.autoplay"])
        assertTrue(set(b, "theme.mode", "DARK").getBoolean("ok"))
        assertEquals("dark", b.values["theme.mode"])
        assertTrue(set(b, "map.style", "topo").getBoolean("ok"))
        assertTrue(set(b, "app.language", "de").getBoolean("ok"))
        assertTrue(set(b, "wake.brief", "off").getBoolean("ok"))
        assertEquals(false, b.values["wake.brief"])
    }

    @Test fun refusesUnknownKeysAndBadValues() {
        val b = MapBackend()
        assertFalse(set(b, "pairing.token", "x").getBoolean("ok"))
        assertFalse(set(b, "notifications.background", false).getBoolean("ok")) // refer-only
        assertFalse(set(b, "theme.mode", "pink").getBoolean("ok"))
        assertFalse(set(b, "voice.autoplay", "maybe").getBoolean("ok"))
        assertEquals("system", b.values["theme.mode"])
        assertNull(AppSettings.validate("app.language", "fr"))
    }

    @Test fun getReturnsOnlyAllowListedValues() {
        val b = MapBackend()
        val out = AppSettings.get(JSONObject().put("keys", JSONArray(listOf("theme.mode", "secret"))), b)
        val values = out.getJSONObject("values")
        assertEquals("system", values.getString("theme.mode"))
        assertFalse(values.has("secret"))
        assertEquals(AppSettings.ALLOW.size, AppSettings.get(JSONObject(), b).getJSONObject("values").length())
    }

    @Test fun deepLinksMapToPagesSectionsAndCards() {
        assertEquals(NavTarget.Page(MorePage.NOTIFICATIONS, "voice"), EntryPoints.parseLink("jarvis://open/notifications/voice"))
        assertEquals(NavTarget.Page(MorePage.APPEARANCE, "theme"), EntryPoints.parseLink("jarvis://open/appearance/theme"))
        assertEquals(NavTarget.Conn("calendar"), EntryPoints.parseLink("jarvis://open/connections/calendar"))
        assertEquals(NavTarget.Page(MorePage.CONNECTIONS), EntryPoints.parseLink("jarvis://open/connections"))
        assertEquals(NavTarget.System(MorePage.ASSISTANT), EntryPoints.parseLink("jarvis://open/assistant"))
        assertNull(EntryPoints.parseLink("https://example.org/x"))
        assertNull(EntryPoints.parseLink("jarvis://open/"))
        assertNull(EntryPoints.parseLink("jarvis://open/x;rm"))
    }

    @Test fun everyHealthEntryPointOpensTheFullPage() {
        val health = NavTarget.Page(MorePage.HEALTH)
        val training = NavTarget.Page(Sections.TRAINING) // Training is its own section now; Health keeps a shortcut
        val healthTraining = NavTarget.Page(MorePage.HEALTH, "training")
        assertEquals(health, EntryPoints.resolve(MorePage.HEALTH)) // More → Health, pinned tool, bottom tab
        assertEquals(health, EntryPoints.resolve("conn:health")) // settings search hit, Connections → Health card
        assertEquals(health, EntryPoints.resolve("connections/health")) // old sheet deep link
        assertEquals(training, EntryPoints.resolve("training"))
        assertEquals(healthTraining, EntryPoints.parseLink("jarvis://open/health/training"))
        assertEquals(health, EntryPoints.ofOpen("health")) // notification open=health
        assertEquals(training, EntryPoints.ofOpen("training"))
        assertNull(EntryPoints.ofOpen("chat"))
        // still a Connections card: location
        assertEquals(NavTarget.Conn("location"), EntryPoints.resolve(MorePage.LOCATION))
    }

    @Test fun healthIsPinnableAsATab() {
        assertTrue(Sections.available(MorePage.HEALTH, mapOf("health" to true), false))
        assertTrue(Sections.available(MorePage.HEALTH, mapOf("workouts" to true), false))
        assertFalse(Sections.available(MorePage.HEALTH, mapOf("health" to false), false))
        assertEquals(listOf(MorePage.HEALTH), Sections.decode(MorePage.HEALTH))
    }
}

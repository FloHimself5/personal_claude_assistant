package io.github.jarvis.companion

import io.github.jarvis.companion.data.LearnWidgetLogic
import io.github.jarvis.companion.data.QuietLogic
import io.github.jarvis.companion.data.QuietPrefs
import io.github.jarvis.companion.data.Roles
import io.github.jarvis.companion.data.ServerLogic
import io.github.jarvis.companion.data.parseStatus
import io.github.jarvis.companion.ui.BadgeLogic
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.RowBadge
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.tools.ToolPins
import io.github.jarvis.companion.ui.tools.ToolRegistry
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class RolesTest {
    private val all = mapOf("dashboard" to true, "jobs" to true, "kitchen" to true, "instances" to true)

    @Test
    fun statusCarriesRoleAndAdminName() {
        val s = parseStatus(JSONObject("""{"name":"J","version":"1","device":"d","ready":true,"role":"user","admin_name":"Alex"}"""))
        assertEquals("user", s.role)
        assertEquals("Alex", s.adminName)
        // older servers send neither: they were single-user, so admin
        assertTrue(Roles.isAdmin(parseStatus(JSONObject("""{"name":"J","version":"1","device":"d","ready":true}""")).role))
    }

    @Test
    fun systemGroupIsAdminOnly() {
        assertEquals(
            listOf("instances", "night", "night_start", "errors", "usage", "updates"),
            Roles.systemEntries("admin").map { it.id },
        )
        assertTrue(Roles.systemEntries("user").isEmpty())
        assertTrue(Roles.systemEntries(null).isNotEmpty()) // status not loaded yet / old server
    }

    @Test
    fun nightShiftRowShowsTheStatusAndOnlyAConfirmedRowStartsIt() {
        assertEquals("/night status", Roles.SystemEntry.NIGHT.command)
        val starting = Roles.SystemEntry.entries.filter { it.command == "/night" || it.command == "/night start" }
        assertEquals(listOf(Roles.SystemEntry.NIGHT_START), starting)
        assertTrue(starting.all { it.confirm })
    }

    @Test
    fun toolsHideAdminToolsForUsers() {
        val admin = ToolRegistry.visible(all, admin = true).map { it.id }
        val user = ToolRegistry.visible(all, admin = false).map { it.id }
        assertTrue("dashboard" in admin && "agents" in admin)
        assertFalse("dashboard" in user || "agents" in user)
        assertTrue("shopping" in user)
        assertTrue(ToolRegistry.unavailable(all, admin = false).none { it.adminOnly })
        assertTrue(ToolPins.resolve(listOf("dashboard", "shopping"), all, admin = false).map { it.id } == listOf("shopping"))
    }

    @Test
    fun serverTabIsAdminOnlyAvailableButNotPinned() {
        assertTrue(Sections.available(MorePage.SERVER, all, true, admin = true))
        assertFalse(Sections.available(MorePage.SERVER, all, true, admin = false))
        assertFalse(Sections.available(MorePage.SERVER, mapOf("kitchen" to true), true, admin = true)) // older server
        assertFalse(MorePage.SERVER in Sections.DEFAULT_PINNED)
        assertTrue(Sections.byId(MorePage.SERVER) != null) // customizable
    }

    @Test
    fun issuesBadgeTheServerRows() {
        val b = BadgeLogic.compute(false, false, false, systemIssues = 2)
        assertEquals(RowBadge.NEEDS_YOU, b[BadgeLogic.SYSTEM_INSTANCES])
        assertEquals(RowBadge.NEEDS_YOU, b[MorePage.SERVER])
        assertTrue(BadgeLogic.compute(false, false, false).isEmpty())
    }

    @Test
    fun helpFromAdminIsForUsersWithAnAdmin() {
        assertTrue(Roles.canAskAdmin("user", "Alex"))
        assertFalse(Roles.canAskAdmin("user", ""))
        assertFalse(Roles.canAskAdmin("admin", "Alex"))
        val tell = Roles.helpTell("Alex", "", "0.4.11", "0.4.11", true)
        assertTrue(tell.startsWith("/tell Alex "))
        assertTrue("0.4.11" in tell && "connected" in tell)
    }

    @Test
    fun quietHoursValidation() {
        assertEquals("22:00-07:00", QuietLogic.window("22:00", "7:00".let { "07:00" }))
        assertEquals("09:05", QuietLogic.time("9:05"))
        assertEquals("", QuietLogic.window("", ""))
        assertNull(QuietLogic.window("22:00", ""))
        assertNull(QuietLogic.window("25:00", "07:00"))
        assertNull(QuietLogic.time("9:5"))
        assertEquals("22:00" to "07:00", QuietLogic.split("22:00-07:00"))
        assertEquals(listOf("09:05", "18:00"), QuietLogic.digests("18:00, 9:05 18:00"))
        assertEquals(emptyList<String>(), QuietLogic.digests(""))
        assertNull(QuietLogic.digests("12:30, nope"))
        assertNull(QuietLogic.digests("1:00,2:00,3:00,4:00,5:00,6:00,7:00"))
        val body = QuietLogic.body(QuietPrefs("22:00-07:00", listOf("12:30")))
        assertEquals("22:00-07:00", body.getString("quiet"))
        assertEquals(QuietPrefs("22:00-07:00", listOf("12:30")), QuietLogic.parse(body))
    }

    @Test
    fun serverOverviewParses() {
        val o = ServerLogic.parse(
            JSONObject(
                """{"issues":3,"instances":[{"name":"a","person":"Alex","role":"admin","up":true,"enabled":true,"version":"0.4.11","issues":2,"app_versions":["0.4.11"]},
                {"name":"s","person":"","role":"user","up":false,"enabled":true,"version":"","issues":1,"app_versions":[]}]}""",
            ),
        )
        assertEquals(3, o.issues)
        assertEquals(listOf("Alex", "s"), o.rows.map { it.title })
        assertFalse(o.rows[1].up)
        assertEquals(listOf("0.4.11"), o.rows[0].appVersions)
    }

    @Test
    fun learnWidgetShowsTheNextTwoOrThreeDueWords() {
        val json = """{"streak":{"current":1,"best":1,"freezes":0},"due":4,"goal_min":10,"minutes_today":0,"goal_progress":0,"level":"A1","placed":true,
            "cards":[{"id":1,"front":"le pain","back":"b","example":"","tags":[]},{"id":2,"front":"l'eau","back":"w","example":"","tags":[]},
            {"id":3,"front":"le lait","back":"m","example":"","tags":[]},{"id":4,"front":"la rue","back":"s","example":"","tags":[]}]}"""
        val t = LearnWidgetLogic.parse(json)
        assertEquals(listOf("le pain", "l'eau", "le lait"), LearnWidgetLogic.words(t))
        assertEquals(2, LearnWidgetLogic.words(t, 2).size)
        assertEquals("le pain · l'eau · le lait", LearnWidgetLogic.wordsLine(t))
    }
}

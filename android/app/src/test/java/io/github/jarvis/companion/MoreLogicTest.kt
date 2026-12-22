package io.github.jarvis.companion

import io.github.jarvis.companion.ui.AppLanguage
import io.github.jarvis.companion.ui.BadgeLogic
import io.github.jarvis.companion.ui.HeaderKind
import io.github.jarvis.companion.ui.HeaderLogic
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.RowBadge
import io.github.jarvis.companion.ui.SettingsEntry
import io.github.jarvis.companion.ui.SettingsSearch
import io.github.jarvis.companion.ui.SetupLogic
import io.github.jarvis.companion.ui.SetupStep
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MoreLogicTest {
    @Test
    fun setupProgressCountsDoneSteps() {
        assertEquals(0 to 5, SetupLogic.progress(emptySet()))
        assertEquals(3 to 5, SetupLogic.progress(setOf(SetupStep.PAIRED, SetupStep.NOTIFICATIONS, SetupStep.MUSIC)))
        assertEquals(5 to 5, SetupLogic.progress(SetupStep.entries.toSet()))
    }

    @Test
    fun setupCardHidesWhenDoneOrDismissed() {
        val some = setOf(SetupStep.PAIRED)
        assertTrue(SetupLogic.visible(some, dismissed = false))
        assertFalse(SetupLogic.visible(some, dismissed = true))
        assertFalse(SetupLogic.visible(SetupStep.entries.toSet(), dismissed = false))
    }

    @Test
    fun badgesAggregate() {
        assertTrue(BadgeLogic.compute(false, false, false).isEmpty())
        assertFalse(BadgeLogic.anyBadge(emptyMap()))
        val b = BadgeLogic.compute(connectionsNeedAction = true, notificationsBlocked = false, updateReady = true)
        assertEquals(RowBadge.NEEDS_YOU, b[MorePage.CONNECTIONS])
        assertEquals(RowBadge.NEW, b[MorePage.UPDATE])
        assertEquals(null, b[MorePage.NOTIFICATIONS])
        assertTrue(BadgeLogic.anyBadge(b))
        assertEquals(RowBadge.NEEDS_YOU, BadgeLogic.compute(false, true, false)[MorePage.NOTIFICATIONS])
    }

    private val entries = listOf(
        SettingsEntry("notifications", "Notifications", "alerts sound push"),
        SettingsEntry("conn:calendar", "Connections > Calendar"),
        SettingsEntry("language", "Language", "english deutsch"),
        SettingsEntry("assistant", "Digital assistant", "power button voice"),
    )

    @Test
    fun searchMatchesTitleAndKeywordsCaseInsensitively() {
        assertEquals(listOf("language"), SettingsSearch.match("ENGLISH", entries).map { it.id })
        assertEquals(listOf("notifications"), SettingsSearch.match("alerts", entries).map { it.id })
        assertEquals(listOf("conn:calendar"), SettingsSearch.match("calen", entries).map { it.id })
    }

    @Test
    fun searchNeedsEveryWordAndIgnoresBlank() {
        assertEquals(listOf("assistant"), SettingsSearch.match("power voice", entries).map { it.id })
        assertTrue(SettingsSearch.match("power alerts", entries).isEmpty())
        assertTrue(SettingsSearch.match("  ", entries).isEmpty())
    }

    @Test
    fun searchRanksTitleHitsFirst() {
        val l = listOf(SettingsEntry("a", "Other", "language"), SettingsEntry("b", "Language"))
        assertEquals(listOf("b", "a"), SettingsSearch.match("language", l).map { it.id })
    }

    @Test
    fun languageFollowsThePhoneUntilOneIsPicked() {
        listOf("de", "de-DE", "de-AT", "de_CH", "DE").forEach { assertEquals(it, "de", AppLanguage.resolve(null, it)) }
        listOf("en-US", "fr-FR", "den", "", null).forEach { assertEquals("$it", "en", AppLanguage.resolve(null, it)) }
        assertEquals("en", AppLanguage.resolve("en", "de-DE")) // a picked language stays
        assertEquals("de", AppLanguage.resolve("de", "en-US"))
        assertEquals("de", AppLanguage.resolve("fr", "de-DE")) // not one of ours: as if never picked
    }

    @Test
    fun theServerIsToldWheneverTheLanguageDiffersFromWhatItKnows() {
        assertEquals(true, AppLanguage.needsSync(null, "en")) // new, or an install from before this rule
        assertEquals(false, AppLanguage.needsSync("en", "en"))
        assertEquals(true, AppLanguage.needsSync("en", "de"))
    }

    @Test
    fun headerGoesAmberWhenBroken() {
        assertEquals(HeaderKind.ONLINE, HeaderLogic.kind(reachable = true, error = false, vpn = false))
        assertEquals(HeaderKind.CHECKING, HeaderLogic.kind(false, false, false))
        assertEquals(HeaderKind.OFFLINE_NO_VPN, HeaderLogic.kind(false, true, false))
        assertEquals(HeaderKind.OFFLINE, HeaderLogic.kind(false, true, true))
        assertTrue(HeaderLogic.broken(HeaderKind.OFFLINE_NO_VPN))
        assertFalse(HeaderLogic.broken(HeaderKind.CHECKING))
    }
}

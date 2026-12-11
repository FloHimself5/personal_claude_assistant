package io.github.jarvis.companion

import io.github.jarvis.companion.ui.AppItem
import io.github.jarvis.companion.ui.AppsSearch
import io.github.jarvis.companion.ui.BadgeLogic
import io.github.jarvis.companion.ui.EntryPoints
import io.github.jarvis.companion.ui.ItemMenu
import io.github.jarvis.companion.ui.KeyList
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.NavTarget
import io.github.jarvis.companion.ui.RowBadge
import io.github.jarvis.companion.ui.SearchProvider
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.SettingsEntry
import io.github.jarvis.companion.ui.Spaces
import io.github.jarvis.companion.ui.tools.ToolRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import io.github.jarvis.companion.ui.tools.ToolAction
import org.junit.Test

class SpacesTest {
    private val everything = mapOf(
        "today" to true, "messages" to true, "dashboard" to true, "vault" to true, "health" to true, "upload" to true, "paperwork" to true,
        "learning" to true, "kitchen" to true, "home" to true, "commute" to true, "parking" to true, "location" to true, "jobs" to true, "instances" to true,
    )
    private val availAll: (String) -> Boolean = { Sections.available(it, everything, true, true) }

    @Test
    fun sixSpaces() = assertEquals(
        listOf("household", "papers", "people", "me", "onthego", "jarvis"),
        Spaces.ALL.map { it.id },
    )

    @Test
    fun everyToolInExactlyOneSpace() {
        val assigned = Spaces.ALL.flatMap { it.tools }
        assertEquals(assigned.size, assigned.toSet().size)
        assertEquals(ToolRegistry.ALL.map { it.id }.toSet(), assigned.toSet())
    }

    @Test
    fun everyAreaInAtMostOneSpaceAndKnown() {
        val areas = Spaces.ALL.flatMap { it.areas }
        assertEquals(areas.size, areas.toSet().size)
        areas.forEach { assertTrue("unknown area $it", Sections.byId(it) != null) }
        // only the chat tab, My day and the dashboard row are outside the spaces
        val outside = Sections.ALL.map { it.id }.toSet() - areas.toSet()
        assertEquals(setOf(Sections.JARVIS, Sections.TODAY, MorePage.DASHBOARD), outside)
    }

    @Test
    fun hubDropsToolsThatDuplicateAnAreaRow() {
        val household = Spaces.byId(Spaces.HOUSEHOLD)!!
        val ids = Spaces.tools(household, everything, true, availAll).map { it.id }
        assertFalse("home" in ids) // the Home area row is there
        assertFalse("shopping" in ids) // opens the Kitchen page like the Kitchen row
        assertTrue("stock" in ids) // own Kitchen tab
        assertTrue("lights_off" in ids)
    }

    @Test
    fun locationToolStaysWhileItsAreaIsHidden() {
        val go = Spaces.byId(Spaces.ON_THE_GO)!!
        assertTrue("location" in Spaces.tools(go, everything, true, availAll).map { it.id })
    }

    @Test
    fun adminOnlyItemsHiddenForUsers() {
        val jarvis = Spaces.byId(Spaces.JARVIS)!!
        val availUser: (String) -> Boolean = { Sections.available(it, everything, true, false) }
        assertFalse(MorePage.SERVER in Spaces.areas(jarvis, false, availUser))
        assertTrue(MorePage.SERVER in Spaces.areas(jarvis, true, availAll))
        val tools = Spaces.tools(jarvis, everything, false, availUser).map { it.id }
        assertEquals(listOf("status"), tools)
    }

    @Test
    fun emptySpacesDisappear() {
        val features = mapOf("kitchen" to true)
        val visible = Spaces.visible(features, false) { Sections.available(it, features, false, false) }.map { it.id }
        assertTrue(Spaces.HOUSEHOLD in visible)
        assertFalse(Spaces.PAPERS in visible) // post, paperwork, files, vault all off
        assertFalse(Spaces.PEOPLE in visible)
    }

    @Test
    fun featureRulesStillApply() {
        val papers = Spaces.byId(Spaces.PAPERS)!!
        val avail: (String) -> Boolean = { Sections.available(it, mapOf("paperwork" to true), false, true) }
        assertEquals(listOf(MorePage.PAPERWORK), Spaces.areas(papers, true, avail))
        // vault is hidden until the server knows the flag
        assertFalse("vault" in Spaces.tools(papers, emptyMap(), true, avail).map { it.id })
    }

    @Test
    fun spaceOfLookupsAndPageIds() {
        assertEquals(Spaces.PAPERS, Spaces.ofTool("library")?.id)
        assertEquals(Spaces.HOUSEHOLD, Spaces.ofArea(MorePage.KITCHEN)?.id)
        assertEquals(Spaces.ME, Spaces.ofPage(Spaces.pageId(Spaces.ME))?.id)
        assertNull(Spaces.ofPage("kitchen"))
    }

    @Test
    fun oldIdsAndLinksStillRoute() {
        assertEquals(NavTarget.Page(Sections.MORE), EntryPoints.resolve("tools"))
        assertEquals(NavTarget.Page(Sections.MORE), EntryPoints.resolve("more"))
        assertEquals(NavTarget.Page(Sections.MORE), EntryPoints.parseLink("jarvis://open/apps"))
        assertEquals(NavTarget.Page(MorePage.SETTINGS), EntryPoints.resolve("settings"))
        assertEquals(NavTarget.Page(MorePage.KITCHEN), EntryPoints.resolve("shopping"))
        assertEquals(NavTarget.Page("space_household"), EntryPoints.parseLink("jarvis://open/space_household"))
        // Files: one native page; the vault stays its own screen; Contracts is a section of Money
        assertEquals(NavTarget.Page(MorePage.FILES), EntryPoints.resolve(MorePage.FILES))
        assertEquals(NavTarget.Page(Sections.MONEY, "contracts"), EntryPoints.resolve("money/contracts"))
        assertEquals(NavTarget.Tool("vault"), EntryPoints.resolve("vault"))
        // every former More page id still resolves to itself
        listOf(MorePage.HEALTH, MorePage.KITCHEN, MorePage.NOTES, MorePage.LISTS, MorePage.US, MorePage.PAPERWORK, MorePage.DID, MorePage.INTERESTS, MorePage.SERVER, MorePage.UPDATE, MorePage.LANGUAGE, MorePage.APPEARANCE, MorePage.MAP_STYLE, MorePage.NOTIFICATIONS, MorePage.CONNECTIONS)
            .forEach { assertEquals(NavTarget.Page(it), EntryPoints.resolve(it)) }
    }

    @Test
    fun itemMenuOffersPinsWhereTheyWork() {
        val kitchen = ItemMenu.of(AppItem.area(MorePage.KITCHEN))
        assertEquals(MorePage.KITCHEN, kitchen.barSection)
        assertEquals("shopping", kitchen.launcherTool)
        val stock = ItemMenu.of(AppItem.tool("stock"))
        assertNull(stock.barSection) // a kitchen tab is not a bar section
        assertEquals("stock", stock.launcherTool)
        val files = ItemMenu.of(AppItem.tool("library"))
        assertEquals(MorePage.FILES, files.barSection)
        assertEquals("library", files.launcherTool)
        assertEquals(Sections.HOME, ItemMenu.of(AppItem.tool("home")).barSection)
        val none = ItemMenu.of("junk")
        assertNull(none.barSection)
        assertNull(none.launcherTool)
    }

    @Test
    fun recentsAndFavourites() {
        var r = emptyList<String>()
        (1..8).forEach { r = KeyList.push(r, "tool:t$it") }
        assertEquals(KeyList.RECENT_MAX, r.size)
        assertEquals("tool:t8", r.first())
        r = KeyList.push(r, "tool:t6")
        assertEquals(listOf("tool:t6", "tool:t8", "tool:t7"), r.take(3))
        assertEquals(r.size, r.toSet().size)
        assertEquals(listOf("area:kitchen"), KeyList.toggle(emptyList(), "area:kitchen"))
        assertEquals(emptyList<String>(), KeyList.toggle(listOf("area:kitchen"), "area:kitchen"))
        assertEquals(r, KeyList.decode(KeyList.encode(r)))
        assertEquals(emptyList<String>(), KeyList.decode(null))
        assertTrue(AppItem.known(AppItem.area(MorePage.KITCHEN)))
        assertTrue(AppItem.known(AppItem.tool("shopping")))
        assertFalse(AppItem.known(AppItem.tool("gone")))
    }

    @Test
    fun badgesOnSpaces() {
        assertEquals(emptyMap<String, RowBadge>(), BadgeLogic.spaces(emptyMap(), 0))
        val papers = BadgeLogic.spaces(mapOf(MorePage.CONNECTIONS to RowBadge.NEEDS_YOU), 0)
        assertEquals(RowBadge.NEEDS_YOU, papers[Spaces.PAPERS])
        assertNull(papers[Spaces.JARVIS])
        assertEquals(RowBadge.NEEDS_YOU, BadgeLogic.spaces(emptyMap(), 2)[Spaces.JARVIS])
        assertEquals(RowBadge.NEEDS_YOU, BadgeLogic.spaces(mapOf(MorePage.SERVER to RowBadge.NEEDS_YOU), 0)[Spaces.JARVIS])
        assertEquals(RowBadge.NEEDS_YOU, BadgeLogic.settings(mapOf(MorePage.UPDATE to RowBadge.NEW, MorePage.NOTIFICATIONS to RowBadge.NEEDS_YOU)))
        assertEquals(RowBadge.NEW, BadgeLogic.settings(mapOf(MorePage.UPDATE to RowBadge.NEW)))
        assertNull(BadgeLogic.settings(emptyMap()))
    }

    @Test
    fun searchCoversAreasToolsSettingsAndHooks() {
        val entries = listOf(
            AppsSearch.areaEntry(MorePage.KITCHEN, "Kitchen", "shopping stock"),
            AppsSearch.toolEntry("vault", "Vault", "encrypted files"),
            SettingsEntry(MorePage.LANGUAGE, "Language", "deutsch english"),
            SettingsEntry("conn:calendar", "Connections › Calendar"),
        )
        assertEquals(listOf(AppItem.area(MorePage.KITCHEN)), AppsSearch.match("stock", entries, emptyList()).map { it.id })
        assertEquals(listOf(AppItem.tool("vault")), AppsSearch.match("encrypt", entries, emptyList()).map { it.id })
        assertEquals(listOf(MorePage.LANGUAGE), AppsSearch.match("deutsch", entries, emptyList()).map { it.id })
        assertEquals(listOf("conn:calendar"), AppsSearch.match("calendar", entries, emptyList()).map { it.id })
        assertTrue(AppsSearch.match("  ", entries, emptyList()).isEmpty())
        // the Files search plugs in later
        val files = SearchProvider { q -> listOf(SettingsEntry("file:1", "Report $q")) }
        assertEquals(listOf("file:1"), AppsSearch.match("zzz", entries, listOf(files)).map { it.id })
    }

    @Test
    fun papersHoldsFilesAndContractsAndOnTheGoHoldsDrive() {
        val feats = mapOf("files" to true, "contracts" to true, "paperwork" to true, "mail" to true)
        val avail: (String) -> Boolean = { Sections.available(it, feats, false, true) }
        val papers = Spaces.byId(Spaces.PAPERS)!!
        assertTrue(MorePage.FILES in Spaces.areas(papers, true, avail))
        val tools = Spaces.tools(papers, feats, true, avail).map { it.id }
        assertTrue("contracts" in tools)
        assertFalse("library" in tools) // duplicates the Files row
        val contracts = ToolRegistry.find("contracts")!!
        assertEquals(ToolAction.Page("money/contracts"), contracts.action)
        assertEquals("drive", Spaces.byId(Spaces.ON_THE_GO)!!.tools.first { it == "drive" })
        assertEquals(ToolAction.Drive, ToolRegistry.find("drive")!!.action)
        // without the files flag the Files row is gone
        assertFalse(Sections.available(MorePage.FILES, emptyMap(), false))
    }
}

package io.github.jarvis.companion.ui

import androidx.compose.ui.graphics.vector.ImageVector
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.tools.Tool
import io.github.jarvis.companion.ui.tools.ToolAction
import io.github.jarvis.companion.ui.tools.ToolRegistry

/**
 * One space of the Apps tab: a themed bundle of [areas] (full pages, [Sections] ids) and [tools] ([ToolRegistry] ids).
 * Pure Kotlin, no Android types (unit tested in SpacesTest).
 */
data class SpaceDef(val id: String, val icon: ImageVector, val areas: List<String>, val tools: List<String>)

object Spaces {
    const val HOUSEHOLD = "household"
    const val PAPERS = "papers"
    const val PEOPLE = "people"
    const val ME = "me"
    const val ON_THE_GO = "onthego"
    const val JARVIS = "jarvis"

    /** Page-id prefix of a space hub (`space_household`); resolves through [EntryPoints] like any page. */
    const val PAGE_PREFIX = "space_"

    /** Areas only the admin instance's owner sees (their pages are admin-only on the server). */
    val ADMIN_AREAS = setOf(MorePage.SERVER)

    val ALL = listOf(
        SpaceDef(HOUSEHOLD, LineIcons.Home, listOf(MorePage.KITCHEN, MorePage.LISTS, Sections.MONEY, Sections.HOME), listOf("shopping", "stock", "recipes", "scan", "cook", "home", "lights_off", "todos")),
        SpaceDef(PAPERS, LineIcons.Papers, listOf(Sections.POST, MorePage.PAPERWORK, MorePage.FILES), listOf("library", "vault", "contracts", "paperwork", "photo")),
        SpaceDef(PEOPLE, LineIcons.Heart, listOf(MorePage.US), listOf("messages")),
        SpaceDef(ME, LineIcons.Leaf, listOf(MorePage.HEALTH, Sections.TRAINING, MorePage.LEARN, MorePage.INTERESTS, MorePage.NOTES), listOf("today", "ask_today", "health", "learn", "voice_memo")),
        SpaceDef(ON_THE_GO, LineIcons.Car, listOf(MorePage.CAR, MorePage.LOCATION), listOf("commute", "car", "drive", "location")),
        SpaceDef(JARVIS, LineIcons.Agents, listOf(MorePage.DID, Sections.INBOX, MorePage.SERVER), listOf("agents", "dashboard", "status")),
    )

    fun byId(id: String) = ALL.firstOrNull { it.id == id }

    fun pageId(space: String) = PAGE_PREFIX + space

    /** The space a hub page id (`space_<id>`) leads to; null for any other page. */
    fun ofPage(page: String): SpaceDef? = if (page.startsWith(PAGE_PREFIX)) byId(page.removePrefix(PAGE_PREFIX)) else null

    fun ofArea(area: String) = ALL.firstOrNull { area in it.areas }

    fun ofTool(tool: String) = ALL.firstOrNull { tool in it.tools }

    /** The area (page id) a tool opens as-is, when it just duplicates that area's row; null for tools with their own target. */
    fun areaOf(tool: Tool): String? = when (val a = tool.action) {
        is ToolAction.Page -> a.page.takeIf { a.kitchenTab == 0 }
        is ToolAction.GoTab -> if (a.tab == "home") Sections.HOME else null
        else -> null
    }

    /** A tool that opens [area] directly (used for "pin to launcher" on an area). */
    fun toolForArea(area: String): Tool? = ToolRegistry.ALL.firstOrNull { areaOf(it) == area }

    /** The space's areas that are offered here: server features and role decide. */
    fun areas(space: SpaceDef, admin: Boolean, avail: (String) -> Boolean): List<String> =
        space.areas.filter { (admin || it !in ADMIN_AREAS) && avail(it) }

    /** The space's tool tiles: available tools, minus those that only duplicate an area row shown above them. */
    fun tools(space: SpaceDef, features: Map<String, Boolean>, admin: Boolean, avail: (String) -> Boolean): List<Tool> {
        val shown = areas(space, admin, avail).toSet()
        return space.tools.mapNotNull(ToolRegistry::find)
            .filter { ToolRegistry.available(it, features, admin) && areaOf(it) !in shown }
    }

    /** The spaces to list: a space without any available item disappears (a plain user gets fewer, simpler tiles). */
    fun visible(features: Map<String, Boolean>, admin: Boolean, avail: (String) -> Boolean): List<SpaceDef> =
        ALL.filter { areas(it, admin, avail).isNotEmpty() || tools(it, features, admin, avail).isNotEmpty() }
}

/** What an item of the Apps tab is: a full page ("area") or a tool. Keys look like `area:kitchen` / `tool:shopping`. */
object AppItem {
    const val AREA = "area:"
    const val TOOL = "tool:"

    fun area(id: String) = AREA + id
    fun tool(id: String) = TOOL + id

    fun isArea(key: String) = key.startsWith(AREA)
    fun isTool(key: String) = key.startsWith(TOOL)

    /** The id behind a key (page id or tool id). */
    fun id(key: String) = key.substringAfter(':')

    /** Does the key still lead somewhere (a known section / tool)? Old recents of removed items drop out. */
    fun known(key: String): Boolean = when {
        isArea(key) -> Sections.byId(id(key)) != null
        isTool(key) -> ToolRegistry.find(id(key)) != null
        else -> false
    }
}

/** The long-press menu of an item: which pins it offers (null = not offered). */
data class ItemActions(val barSection: String?, val launcherTool: String?)

object ItemMenu {
    fun of(key: String): ItemActions {
        val id = AppItem.id(key)
        return when {
            AppItem.isArea(key) -> ItemActions(id.takeIf { Sections.byId(it) != null }, Spaces.toolForArea(id)?.id)
            AppItem.isTool(key) -> ItemActions(
                ToolRegistry.find(id)?.let(Spaces::areaOf)?.takeIf { Sections.byId(it) != null },
                id.takeIf { ToolRegistry.find(it) != null },
            )
            else -> ItemActions(null, null)
        }
    }
}

/** A small ordered list of keys kept on the phone: "recently used" and favourites. */
object KeyList {
    const val RECENT_MAX = 6

    /** [key] moved to the front, no duplicates, at most [max]. */
    fun push(list: List<String>, key: String, max: Int = RECENT_MAX): List<String> = (listOf(key) + list.filter { it != key }).take(max)

    /** Adds [key] at the end, or removes it when present. */
    fun toggle(list: List<String>, key: String): List<String> = if (key in list) list - key else list + key

    fun encode(list: List<String>) = list.joinToString(",")

    fun decode(raw: String?): List<String> = raw?.split(",")?.filter { it.isNotBlank() }.orEmpty()
}

/** Extra search source for the Apps search (the Files search hooks in here later). */
fun interface SearchProvider {
    fun search(query: String): List<SettingsEntry>
}

/** Search over everything in Apps: areas, tools, settings pages and connection cards (the id prefix tells the kind). */
object AppsSearch {
    const val PAGE = "page:"

    val providers = mutableListOf<SearchProvider>()

    fun match(query: String, entries: List<SettingsEntry>, extra: List<SearchProvider> = providers): List<SettingsEntry> =
        SettingsSearch.match(query, entries) + extra.flatMap { it.search(query) }

    fun areaEntry(id: String, title: String, keywords: String = "") = SettingsEntry(AppItem.area(id), title, keywords)
    fun toolEntry(id: String, title: String, keywords: String = "") = SettingsEntry(AppItem.tool(id), title, keywords)
    fun pageEntry(id: String, title: String, keywords: String = "") = SettingsEntry(PAGE + id, title, keywords)
}

package io.github.jarvis.companion.ui

import io.github.jarvis.companion.ui.front.FrontPages

/** Where an entry point leads: a full page (More page or tab id, optional section), a Connections card sheet, or a system screen. */
sealed interface NavTarget {
    data class Page(val id: String, val section: String? = null) : NavTarget
    data class Conn(val card: String) : NavTarget
    data class System(val what: String) : NavTarget
    /** A tool of the registry (e.g. the Files tile) rather than a page. */
    data class Tool(val id: String) : NavTarget
}

/**
 * One mapping for every way into a page: deep links (`jarvis://open/<page>[/<section>]`, from settings replies and
 * notifications), `goTo` names, notice `open` values, pinned tools, settings-search hits and Connections cards.
 * Health is a full page ([MorePage.HEALTH]); its old Connections sheet and the "training" names lead there too.
 * Pure Kotlin (unit tested).
 */
object EntryPoints {
    const val SCHEME = "jarvis://open/"
    private const val CONN_PREFIX = "conn:"

    /** Cards that are full pages now (their old sheet is gone). */
    private val CARD_PAGES = mapOf("health" to MorePage.HEALTH)

    /** Retired / alias page ids. */
    private val ALIASES = mapOf(
        "training" to (Sections.TRAINING to null),
        "workouts" to (Sections.TRAINING to null),
        MorePage.CONNECTION to (MorePage.CONNECTIONS to null),
        "shopping" to (MorePage.KITCHEN to null),
        "voice" to (MorePage.NOTIFICATIONS to "voice"),
        "settings" to (MorePage.SETTINGS to null),
        // the Tools screen and the old More list are the Apps tab now
        MorePage.TOOLS to (Sections.MORE to null),
        "apps" to (Sections.MORE to null),
    )

    /** Ids that open a tool instead of a page (the vault is its own secure activity; Files is a native page). */
    private val TOOL_PAGES = mapOf("vault" to "vault")

    /** A raw id (page, `conn:<card>`, `connections/<card>`, `health/training`, alias) as a target. */
    fun resolve(raw: String): NavTarget {
        val r = raw.trim().trim('/')
        if (r.startsWith(CONN_PREFIX)) return card(r.removePrefix(CONN_PREFIX))
        val parts = r.split('/').filter { it.isNotEmpty() }
        val head = parts.firstOrNull().orEmpty()
        val section = parts.getOrNull(1)
        if (head == MorePage.CONNECTIONS && section != null) return card(section)
        if (head == MorePage.ASSISTANT) return NavTarget.System(MorePage.ASSISTANT)
        TOOL_PAGES[head]?.let { return NavTarget.Tool(it) }
        ALIASES[head]?.let { (id, sec) -> return NavTarget.Page(id, section ?: sec) }
        // Location still lives in its Connections card
        if (head == MorePage.LOCATION) return NavTarget.Conn(MorePage.LOCATION)
        return NavTarget.Page(head, section)
    }

    /** Whether a page of that name exists; a link with any other name shows a hint and stays where the user is. */
    fun known(id: String): Boolean = id in PAGES || Sections.byId(id) != null || Spaces.ofPage(id) != null

    private val PAGES = setOf(
        Sections.MORE, Sections.FRONT, Sections.CUSTOMIZE, FrontPages.ALL_APPS, FrontPages.SETTINGS, MorePage.SETTINGS, MorePage.CONNECTIONS,
        MorePage.UPDATE, MorePage.NOTIFICATIONS, MorePage.APPEARANCE, MorePage.MAP_STYLE, MorePage.LANGUAGE,
    )

    private fun card(key: String): NavTarget = CARD_PAGES[key]?.let { NavTarget.Page(it) } ?: NavTarget.Conn(key)

    /** A `jarvis://open/...` link as a target; null for any other URL. */
    fun parseLink(url: String): NavTarget? {
        if (!url.startsWith(SCHEME)) return null
        val path = url.removePrefix(SCHEME).substringBefore('?').substringBefore('#')
        if (path.isBlank() || !path.all { it.isLetterOrDigit() || it == '_' || it == '/' || it == '-' }) return null
        return resolve(path)
    }

    /** A notification's `open` value (or a widget/shortcut goTo name) as a target; null = the chat handles it. */
    fun ofOpen(open: String): NavTarget? = when (open) {
        "health", "training" -> resolve(open)
        else -> if (open.startsWith(SCHEME)) parseLink(open) else null
    }

    /** The `goTo` name for a notification's `open` value, by the same names as cards and inbox items; null = the message in the chat. */
    fun noticeGoTo(open: String): String? = when (val r = cardRoute(open)) {
        null, "jarvis" -> null
        "mealplan", "recipes" -> r // tabs of the kitchen
        else -> OPEN_PREFIX + r
    }

    /** Names a My day card or Inbox item may carry that open something; goTo-style names ("mealplan", "recipes") route via the view model. */
    private val CARD_NAMES = setOf(
        "mealplan", "recipes", "paperwork", "money", "learn", "us", "interests", "did", "post", "today", "home", "inbox",
        "notes", "lists", "files", "health", "training", "kitchen", "location", "car", "server", "connections", "notifications", "settings",
    )

    /**
     * Route for a card/notice target: a name [CARD_NAMES] knows, `jarvis` for chat targets, or a `jarvis://open/..` page;
     * null when unknown (the caller shows a hint instead of dropping the user into the chat).
     */
    fun cardRoute(name: String): String? = when {
        name == "jarvis" || name == "chat" || name.startsWith("task:") -> "jarvis"
        name in CARD_NAMES -> name
        name.startsWith(SCHEME) -> parseLink(name)?.let { name.removePrefix(SCHEME) }
        else -> null
    }
}

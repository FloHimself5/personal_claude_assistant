package io.github.jarvis.companion.ui

/** Pure rules behind the Apps tab (formerly More) (no Android types, unit-tested): setup progress, row badges, settings search, header. */

/** The first-run checklist on More. Each step is checked locally on the phone. */
enum class SetupStep { PAIRED, NOTIFICATIONS, CALENDAR, ASSISTANT, MUSIC }

object SetupLogic {
    /** "3 of 5 done" as (done, total); only known steps count. */
    fun progress(done: Set<SetupStep>): Pair<Int, Int> = done.count { it in SetupStep.entries } to SetupStep.entries.size

    /** The card shows until every step is done or the user dismissed it. */
    fun visible(done: Set<SetupStep>, dismissed: Boolean): Boolean {
        val (d, total) = progress(done)
        return !dismissed && d < total
    }
}

/** The two kinds of row badge: something needs the user (amber), something is new (accent). */
enum class RowBadge { NEEDS_YOU, NEW }

object BadgeLogic {
    const val SYSTEM_INSTANCES = "system_instances"

    /** RowBadge per More row id ([MorePage] ids). A row never shows more than one badge; "needs you" wins. */
    fun compute(connectionsNeedAction: Boolean, notificationsBlocked: Boolean, updateReady: Boolean, systemIssues: Int = 0): Map<String, RowBadge> = buildMap {
        // admin: issues across all instances (Server tab and the System > Instances row)
        if (systemIssues > 0) { put(SYSTEM_INSTANCES, RowBadge.NEEDS_YOU); put(MorePage.SERVER, RowBadge.NEEDS_YOU) }
        if (updateReady) put(MorePage.UPDATE, RowBadge.NEW)
        if (connectionsNeedAction) put(MorePage.CONNECTIONS, RowBadge.NEEDS_YOU)
        if (notificationsBlocked) put(MorePage.NOTIFICATIONS, RowBadge.NEEDS_YOU)
    }

    /**
     * Badges of the Apps space tiles, derived from the row badges: Papers when a connection needs you (deadlines of letters
     * join in via [MorePage.PAPERWORK] when the app has that data; [fileDeadlines] = files with an open deadline), Jarvis when asks wait in the inbox or the system has issues.
     */
    fun spaces(badges: Map<String, RowBadge>, inboxCount: Int, fileDeadlines: Int = 0): Map<String, RowBadge> = buildMap {
        val papers = (if (fileDeadlines > 0) RowBadge.NEEDS_YOU else null) ?: badges[MorePage.PAPERWORK] ?: badges[MorePage.CONNECTIONS]?.takeIf { it == RowBadge.NEEDS_YOU }
        if (papers != null) put(Spaces.PAPERS, papers)
        if (inboxCount > 0 || badges[MorePage.SERVER] == RowBadge.NEEDS_YOU) put(Spaces.JARVIS, RowBadge.NEEDS_YOU)
    }

    /** The "Settings" row: the worst badge of the pages inside it. */
    fun settings(badges: Map<String, RowBadge>): RowBadge? {
        val inside = listOf(MorePage.CONNECTIONS, MorePage.NOTIFICATIONS, MorePage.UPDATE).mapNotNull { badges[it] }
        return if (RowBadge.NEEDS_YOU in inside) RowBadge.NEEDS_YOU else inside.firstOrNull()
    }

    /** The dot on the More tab in the bottom bar. */
    fun anyBadge(badges: Map<String, RowBadge>) = badges.isNotEmpty()
}

/** One searchable settings page or Connections card. [keywords] are extra words that also match. */
data class SettingsEntry(val id: String, val title: String, val keywords: String = "")

object SettingsSearch {
    /**
     * Entries matching [query]: every word of the query must occur in the title or keywords (case-insensitive).
     * Title matches come first; a blank query matches nothing (the sheet then lists all entries itself).
     */
    fun match(query: String, entries: List<SettingsEntry>): List<SettingsEntry> {
        val words = query.trim().lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (words.isEmpty()) return emptyList()
        return entries
            .filter { e -> val hay = (e.title + " " + e.keywords).lowercase(); words.all { it in hay } }
            .sortedBy { e -> if (words.all { it in e.title.lowercase() }) 0 else 1 }
    }
}

/** How the status header on More reads. */
enum class HeaderKind { ONLINE, CHECKING, OFFLINE, OFFLINE_NO_VPN }

object HeaderLogic {
    /** [reachable]: `/status` answered; [error]: the last `/status` failed; [vpn]: a VPN transport is up. */
    fun kind(reachable: Boolean, error: Boolean, vpn: Boolean): HeaderKind = when {
        reachable -> HeaderKind.ONLINE
        !error -> HeaderKind.CHECKING
        !vpn -> HeaderKind.OFFLINE_NO_VPN
        else -> HeaderKind.OFFLINE
    }

    fun broken(kind: HeaderKind) = kind == HeaderKind.OFFLINE || kind == HeaderKind.OFFLINE_NO_VPN
}

/** The app's UI language: the one the user picked, else the phone's (German phone: German, any other: English). */
object AppLanguage {
    const val EN = "en"
    const val DE = "de"
    val ALL = listOf(EN, DE)

    /** [stored]: the picked language, null when never picked; [phone]: the phone's first language ("de-AT"). */
    fun resolve(stored: String?, phone: String?): String =
        stored?.takeIf { it in ALL } ?: if (phone.orEmpty().lowercase().split('-', '_')[0] == DE) DE else EN

    /** The server gets the language whenever it differs from the one it was told last ([sent]; null: never, or unknown). */
    fun needsSync(sent: String?, current: String): Boolean = sent != current
}

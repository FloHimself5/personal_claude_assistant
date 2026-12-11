package io.github.jarvis.companion.ui

/** Pure rules behind the More tab (no Android types, unit-tested): setup progress, row badges, settings search, header. */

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

/** The app's UI language: English unless the user picked another one (also for installs that never chose). */
object AppLanguage {
    const val EN = "en"
    const val DE = "de"
    const val DEFAULT = EN
    val ALL = listOf(EN, DE)

    fun resolve(stored: String?): String = stored?.takeIf { it in ALL } ?: DEFAULT
}

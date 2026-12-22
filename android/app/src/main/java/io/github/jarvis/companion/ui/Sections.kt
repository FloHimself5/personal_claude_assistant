package io.github.jarvis.companion.ui

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.materialIcon
import androidx.compose.material.icons.materialPath
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.Done
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Email
import androidx.compose.material.icons.filled.Favorite
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.filled.ShoppingCart
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Place
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R

/** A full-screen section that can live in the bottom bar or inside More. [id] doubles as the More sub-page id. */
data class Section(val id: String, val title: String, val detail: String, val icon: ImageVector?)

object Sections {
    const val JARVIS = "jarvis"
    const val TODAY = "today"
    const val HOME = "home"
    const val MONEY = "money"
    const val MORE = "more"
    const val INBOX = "inbox"
    const val POST = "post"
    const val CUSTOMIZE = "customize"
    /** Training (workouts): its own pinnable section with Today | Plan | History. */
    const val TRAINING = "training"
    /** The front page: start screen of the new layout, not a section of its own (see ui/front). */
    const val FRONT = "front"
    const val MAX_PINNED = 5

    val ALL = listOf(
        Section(JARVIS, "Jarvis", "Chat with Jarvis", null),
        Section(TODAY, "My day", "Smart cards for your day", Icons.Default.DateRange),
        Section(HOME, "Home", "Lights", Icons.Default.Home),
        Section(MONEY, "Money", "Shared expenses, balance, analysis", WalletIcon),
        Section(INBOX, "Inbox", "Decisions waiting for you", Icons.Default.Notifications),
        Section(POST, "Post", "Mail sorted: reply, info, bulk", Icons.Default.Email),
        Section(MorePage.KITCHEN, "Kitchen", "Shopping list, stock, recipes, scan", Icons.Default.ShoppingCart),
        Section(MorePage.LEARN, "Learn", "Practice sessions", Icons.Default.Star),
        Section(MorePage.NOTES, "Notes", "Quick notes and journal", Icons.Default.Edit),
        Section(MorePage.PAPERWORK, "Paperwork", "Scan letters, deadlines, archive", Icons.Default.Email),
        Section(MorePage.DID, "Jarvis did", "What Jarvis did on its own, undo, levels", Icons.Default.Done),
        Section(MorePage.LISTS, "Lists", "Packing lists, films to watch, gift ideas", Icons.Default.Check),
        Section(MorePage.FILES, "Files", "Letters, receipts, contracts, photos, search", FolderIcon),
        Section(MorePage.INTERESTS, "Interests", "What you follow, For you, spoiler guard", Icons.Default.Star),
        Section(MorePage.US, "Us", "Bucket list and date night", Icons.Default.Favorite),
        Section(MorePage.HEALTH, "Health", "Health Connect sync and trends", Icons.Default.Favorite),
        Section(TRAINING, "Training", "Workout plan, running workout, history", DumbbellIcon),
        Section(MorePage.LOCATION, "Location", "Tracking, zones, pause", Icons.Default.LocationOn),
        Section(MorePage.CAR, "Car", "Bluetooth car, parking spot", Icons.Default.Place),
        Section(MorePage.DASHBOARD, "Dashboard", "Usage, jobs, errors, panels", Icons.Default.Info),
        // admin only, available but not pinned by default (Roles, R17)
        Section(MorePage.SERVER, "Server", "Instances, status, restart", Icons.Default.Settings),
    )
    val DEFAULT_PINNED = listOf(JARVIS, TODAY, HOME, MONEY)

    /** Default bar before the user customises it: with mail triage on, Post takes Money's slot (Money moves to More). */
    fun defaultPinned(avail: (String) -> Boolean): List<String> =
        if (avail(POST)) listOf(JARVIS, TODAY, POST, HOME) else DEFAULT_PINNED

    fun byId(id: String) = ALL.firstOrNull { it.id == id }

    /** Localized title / detail of a section (string resources; null for ids that are not sections). */
    fun titleRes(id: String): Int? = when (id) {
        JARVIS -> R.string.sec_jarvis_title
        TODAY -> R.string.sec_today_title
        HOME -> R.string.sec_home_title
        MONEY -> R.string.sec_money_title
        INBOX -> R.string.sec_inbox_title
        POST -> R.string.sec_post_title
        MorePage.KITCHEN -> R.string.sec_kitchen_title
        MorePage.LEARN -> R.string.sec_learn_title
        MorePage.NOTES -> R.string.sec_notes_title
        MorePage.PAPERWORK -> R.string.sec_paperwork_title
        MorePage.DID -> R.string.sec_did_title
        MorePage.LISTS -> R.string.sec_lists_title
        MorePage.FILES -> R.string.sec_files_title
        MorePage.INTERESTS -> R.string.sec_interests_title
        MorePage.US -> R.string.sec_us_title
        MorePage.HEALTH -> R.string.sec_health_title
        TRAINING -> R.string.sec_training_title
        MorePage.LOCATION -> R.string.sec_location_title
        MorePage.CAR -> R.string.sec_car_title
        MorePage.DASHBOARD -> R.string.sec_dashboard_title
        MorePage.SERVER -> R.string.sec_server_title
        else -> null
    }

    fun detailRes(id: String): Int? = when (id) {
        JARVIS -> R.string.sec_jarvis_detail
        TODAY -> R.string.sec_today_detail
        HOME -> R.string.sec_home_detail
        MONEY -> R.string.sec_money_detail
        INBOX -> R.string.sec_inbox_detail
        POST -> R.string.sec_post_detail
        MorePage.KITCHEN -> R.string.sec_kitchen_detail
        MorePage.LEARN -> R.string.sec_learn_detail
        MorePage.NOTES -> R.string.sec_notes_detail
        MorePage.PAPERWORK -> R.string.sec_paperwork_detail
        MorePage.DID -> R.string.sec_did_detail
        MorePage.LISTS -> R.string.sec_lists_detail
        MorePage.FILES -> R.string.sec_files_detail
        MorePage.INTERESTS -> R.string.sec_interests_detail
        MorePage.US -> R.string.sec_us_detail
        MorePage.HEALTH -> R.string.sec_health_detail
        TRAINING -> R.string.sec_training_detail
        MorePage.LOCATION -> R.string.sec_location_detail
        MorePage.CAR -> R.string.sec_car_detail
        MorePage.DASHBOARD -> R.string.sec_dashboard_detail
        MorePage.SERVER -> R.string.sec_server_detail
        else -> null
    }

    /** Whether the server/app offers [id] (status unknown yet: assume yes so the bar does not jump). */
    fun available(id: String, features: Map<String, Boolean>?, hasDashboard: Boolean, admin: Boolean = true): Boolean = when (id) {
        HOME -> features == null || features["home"] == true
        MONEY -> features == null || features["expenses"] == true
        INBOX -> features == null || features["inbox"] == true
        POST -> features?.get("mail") == true
        MorePage.KITCHEN -> features == null || features["kitchen"] == true
        MorePage.LEARN -> features == null || features["learning"] == true
        MorePage.NOTES -> features == null || features["notes"] == true
        MorePage.PAPERWORK -> features?.get("paperwork") == true
        MorePage.DID -> features?.get("autonomy") == true
        MorePage.LISTS -> features == null || features["lists"] == true
        MorePage.FILES -> features?.get("files") == true
        MorePage.INTERESTS -> features?.get("interests") == true
        MorePage.US -> features?.get("us") == true
        // Health is a full page again (Health Connect, today, trends, Training); Orte stays a Verbindungen card
        MorePage.HEALTH -> features == null || features["health"] == true || features["workouts"] == true
        TRAINING -> features == null || features["workouts"] == true
        MorePage.LOCATION -> false
        MorePage.CAR -> features == null || features["parking"] == true
        MorePage.DASHBOARD -> hasDashboard
        MorePage.SERVER -> admin && features?.get("instances") == true
        else -> true
    }

    fun encode(ids: List<String>) = ids.joinToString(",")
    fun decode(s: String?): List<String>? = s?.split(",")?.filter { id -> ALL.any { it.id == id } }
}

/** Pinned bottom-bar sections (SharedPreferences). `null` = never customised → [Sections.DEFAULT_PINNED]. */
class SectionStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("tab_layout", Context.MODE_PRIVATE)
    var stored: List<String>? by mutableStateOf(Sections.decode(prefs.getString(KEY, null)))
        private set

    /** Pinned ids that are available, in order, capped at [Sections.MAX_PINNED]. */
    fun pinned(avail: (String) -> Boolean) = (stored ?: Sections.defaultPinned(avail)).filter(avail).distinct().take(Sections.MAX_PINNED)

    private fun save(ids: List<String>) {
        stored = ids
        prefs.edit().putString(KEY, Sections.encode(ids)).apply()
    }

    /** Pin/unpin; returns false when the bar is full. */
    fun toggle(id: String, avail: (String) -> Boolean): Boolean {
        val cur = pinned(avail)
        if (id in cur) { save(cur - id); return true }
        if (cur.size >= Sections.MAX_PINNED) return false
        save(cur + id)
        return true
    }

    fun move(id: String, delta: Int, avail: (String) -> Boolean) {
        val cur = pinned(avail).toMutableList()
        val i = cur.indexOf(id)
        val j = i + delta
        if (i < 0 || j !in cur.indices) return
        cur.add(j, cur.removeAt(i))
        save(cur)
    }

    fun reset() {
        stored = null
        prefs.edit().remove(KEY).apply()
    }

    private companion object {
        const val KEY = "pinned"
    }
}

/** Apps → Settings → Customize tabs: pin toggles plus up/down ordering for the bottom bar. */
@Composable
fun CustomizeTabsScreen(store: SectionStore, avail: (String) -> Boolean) {
    var msg by androidx.compose.runtime.remember { mutableStateOf<String?>(null) }
    val full = stringResource(R.string.cust_full)
    val pinned = store.pinned(avail)
    val rest = Sections.ALL.filter { avail(it.id) && it.id !in pinned }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        MonoLabel(stringResource(R.string.cust_pinned, pinned.size, Sections.MAX_PINNED))
        msg?.let { Text(it, color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
        pinned.forEachIndexed { i, id ->
            val s = Sections.byId(id) ?: return@forEachIndexed
            GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, border = Jarvis.Border) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    SectionIcon(s)
                    Text(Sections.titleRes(s.id)?.let { stringResource(it) } ?: s.title, Modifier.weight(1f).padding(start = 10.dp), color = Jarvis.Text)
                    IconButton(onClick = { store.move(id, -1, avail) }, enabled = i > 0) { Icon(Icons.Default.KeyboardArrowUp, stringResource(R.string.cust_up), tint = Jarvis.Accent) }
                    IconButton(onClick = { store.move(id, 1, avail) }, enabled = i < pinned.lastIndex) { Icon(Icons.Default.KeyboardArrowDown, stringResource(R.string.cust_down), tint = Jarvis.Accent) }
                    Switch(true, { store.toggle(id, avail); msg = null })
                }
            }
        }
        if (rest.isNotEmpty()) MonoLabel(stringResource(R.string.cust_in_more), Modifier.padding(top = 8.dp))
        rest.forEach { s ->
            GlassCard(Modifier.fillMaxWidth(), padding = 8.dp) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    SectionIcon(s)
                    Text(Sections.titleRes(s.id)?.let { stringResource(it) } ?: s.title, Modifier.weight(1f).padding(start = 10.dp), color = Jarvis.TextMuted)
                    Switch(false, { msg = if (store.toggle(s.id, avail)) null else full })
                }
            }
        }
        Pill(stringResource(R.string.cust_reset), Modifier.padding(top = 8.dp)) { store.reset(); msg = null }
    }
}

@Composable
fun SectionIcon(s: Section, tint: androidx.compose.ui.graphics.Color = Jarvis.Accent) {
    if (s.icon != null) Icon(s.icon, null, tint = tint) else GlowDot(Modifier.padding(5.dp).size(14.dp), color = tint)
}


/** Wallet glyph (not in the core icon set). */
val WalletIcon: ImageVector by lazy {
    materialIcon("Wallet") {
        materialPath {
            moveTo(21f, 18f); verticalLineToRelative(1f)
            curveToRelative(0f, 1.1f, -0.9f, 2f, -2f, 2f); horizontalLineTo(5f)
            curveToRelative(-1.11f, 0f, -2f, -0.9f, -2f, -2f); verticalLineTo(5f)
            curveToRelative(0f, -1.1f, 0.89f, -2f, 2f, -2f); horizontalLineToRelative(14f)
            curveToRelative(1.1f, 0f, 2f, 0.9f, 2f, 2f); verticalLineToRelative(1f); horizontalLineToRelative(-9f)
            curveToRelative(-1.11f, 0f, -2f, 0.9f, -2f, 2f); verticalLineToRelative(8f)
            curveToRelative(0f, 1.1f, 0.89f, 2f, 2f, 2f); horizontalLineToRelative(9f); close()
            moveTo(12f, 16f); horizontalLineToRelative(10f); verticalLineTo(8f); horizontalLineTo(12f); verticalLineToRelative(8f); close()
            moveTo(16f, 13.5f)
            curveToRelative(-0.83f, 0f, -1.5f, -0.67f, -1.5f, -1.5f); reflectiveCurveToRelative(0.67f, -1.5f, 1.5f, -1.5f)
            reflectiveCurveToRelative(1.5f, 0.67f, 1.5f, 1.5f); reflectiveCurveToRelative(-0.67f, 1.5f, -1.5f, 1.5f); close()
        }
    }
}

/** Folder glyph (not in the core icon set). */
val FolderIcon: ImageVector by lazy {
    materialIcon("Folder") {
        materialPath {
            moveTo(10f, 4f); horizontalLineTo(4f)
            curveToRelative(-1.1f, 0f, -1.99f, 0.9f, -1.99f, 2f); lineTo(2f, 18f)
            curveToRelative(0f, 1.1f, 0.9f, 2f, 2f, 2f); horizontalLineToRelative(16f)
            curveToRelative(1.1f, 0f, 2f, -0.9f, 2f, -2f); verticalLineTo(8f)
            curveToRelative(0f, -1.1f, -0.9f, -2f, -2f, -2f); horizontalLineToRelative(-8f); close()
        }
    }
}

/** Dumbbell glyph (not in the core icon set). */
val DumbbellIcon: ImageVector by lazy {
    materialIcon("Dumbbell") {
        materialPath {
            moveTo(20.57f, 14.86f); lineTo(22f, 13.43f); lineTo(20.57f, 12f); lineTo(17f, 15.57f); lineTo(8.43f, 7f); lineTo(12f, 3.43f)
            lineTo(10.57f, 2f); lineTo(9.14f, 3.43f); lineTo(7.71f, 2f); lineTo(5.57f, 4.14f); lineTo(4.14f, 2.71f); lineTo(2.71f, 4.14f)
            lineTo(4.14f, 5.57f); lineTo(2f, 7.71f); lineTo(3.43f, 9.14f); lineTo(2f, 10.57f); lineTo(3.43f, 12f); lineTo(7f, 8.43f)
            lineTo(15.57f, 17f); lineTo(12f, 20.57f); lineTo(13.43f, 22f); lineTo(14.86f, 20.57f); lineTo(16.29f, 22f); lineTo(18.43f, 19.86f)
            lineTo(19.86f, 21.29f); lineTo(21.29f, 19.86f); lineTo(19.86f, 18.43f); lineTo(22f, 16.29f); close()
        }
    }
}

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
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.Favorite
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.filled.ShoppingCart
import androidx.compose.material.icons.filled.Info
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
import androidx.compose.ui.unit.dp

/** A full-screen section that can live in the bottom bar or inside More. [id] doubles as the More sub-page id. */
data class Section(val id: String, val title: String, val detail: String, val icon: ImageVector?)

object Sections {
    const val JARVIS = "jarvis"
    const val TODAY = "today"
    const val HOME = "home"
    const val MONEY = "money"
    const val MORE = "more"
    const val CUSTOMIZE = "customize"
    const val MAX_PINNED = 5

    val ALL = listOf(
        Section(JARVIS, "Jarvis", "Chat with Jarvis", null),
        Section(TODAY, "Today", "Timeline of your day", Icons.Default.DateRange),
        Section(HOME, "Home", "Lights", Icons.Default.Home),
        Section(MONEY, "Money", "Shared expenses, balance, analysis", WalletIcon),
        Section(MorePage.KITCHEN, "Kitchen", "Shopping list, stock, recipes, scan", Icons.Default.ShoppingCart),
        Section(MorePage.LEARN, "Learn", "Practice sessions", Icons.Default.Star),
        Section(MorePage.HEALTH, "Health", "Health Connect sync and trends", Icons.Default.Favorite),
        Section(MorePage.LOCATION, "Location", "Tracking, zones, pause", Icons.Default.LocationOn),
        Section(MorePage.CAR, "Car", "Bluetooth car, parking spot", Icons.Default.Place),
        Section(MorePage.DASHBOARD, "Dashboard", "Usage, jobs, errors, panels", Icons.Default.Info),
        Section(MorePage.TOOLS, "Tools", "Everything Jarvis offers", Icons.Default.Build),
    )
    val DEFAULT_PINNED = listOf(JARVIS, TODAY, HOME, MONEY)

    fun byId(id: String) = ALL.firstOrNull { it.id == id }

    /** Whether the server/app offers [id] (status unknown yet: assume yes so the bar does not jump). */
    fun available(id: String, features: Map<String, Boolean>?, hasDashboard: Boolean): Boolean = when (id) {
        HOME -> features == null || features["home"] == true
        MONEY -> features == null || features["expenses"] == true
        MorePage.KITCHEN -> features == null || features["kitchen"] == true
        MorePage.LEARN -> features == null || features["learning"] == true
        // Gesundheit and Orte moved into Verbindungen (cards); the old sections stay reachable only through it
        MorePage.HEALTH, MorePage.LOCATION -> false
        MorePage.CAR -> features == null || features["parking"] == true
        MorePage.DASHBOARD -> hasDashboard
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
    fun pinned(avail: (String) -> Boolean) = (stored ?: Sections.DEFAULT_PINNED).filter(avail).distinct().take(Sections.MAX_PINNED)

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

/** More → Customize tabs: pin toggles plus up/down ordering for the bottom bar. */
@Composable
fun CustomizeTabsScreen(store: SectionStore, avail: (String) -> Boolean) {
    var msg by androidx.compose.runtime.remember { mutableStateOf<String?>(null) }
    val pinned = store.pinned(avail)
    val rest = Sections.ALL.filter { avail(it.id) && it.id !in pinned }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        MonoLabel("${pinned.size} of ${Sections.MAX_PINNED} pinned · More is always last")
        msg?.let { Text(it, color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
        pinned.forEachIndexed { i, id ->
            val s = Sections.byId(id) ?: return@forEachIndexed
            GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, border = Jarvis.Border) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    SectionIcon(s)
                    Text(s.title, Modifier.weight(1f).padding(start = 10.dp), color = Jarvis.Text)
                    IconButton(onClick = { store.move(id, -1, avail) }, enabled = i > 0) { Icon(Icons.Default.KeyboardArrowUp, "Move up", tint = Jarvis.Accent) }
                    IconButton(onClick = { store.move(id, 1, avail) }, enabled = i < pinned.lastIndex) { Icon(Icons.Default.KeyboardArrowDown, "Move down", tint = Jarvis.Accent) }
                    Switch(true, { store.toggle(id, avail); msg = null })
                }
            }
        }
        if (rest.isNotEmpty()) MonoLabel("In More", Modifier.padding(top = 8.dp))
        rest.forEach { s ->
            GlassCard(Modifier.fillMaxWidth(), padding = 8.dp) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    SectionIcon(s)
                    Text(s.title, Modifier.weight(1f).padding(start = 10.dp), color = Jarvis.TextMuted)
                    Switch(false, { msg = if (store.toggle(s.id, avail)) null else "The bar is full: unpin one first." })
                }
            }
        }
        Pill("Reset to default", Modifier.padding(top = 8.dp)) { store.reset(); msg = null }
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

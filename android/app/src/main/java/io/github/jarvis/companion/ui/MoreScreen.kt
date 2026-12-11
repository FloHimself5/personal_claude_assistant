package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

/** Sub-pages of the More tab. */
object MorePage {
    const val TOOLS = "tools"
    const val DASHBOARD = "dashboard"
    const val HEALTH = "health"
    const val KITCHEN = "kitchen"
    const val LOCATION = "location"
    const val NOTIFICATIONS = "notifications"
    const val CAR = "car"
    const val CONNECTION = "connection"
    const val LEARN = "learn"
    const val UPDATE = "update"
    const val CONNECTIONS = "connections"

    fun title(page: String) = when (page) {
        TOOLS -> "Tools"
        DASHBOARD -> "Dashboard"
        HEALTH -> "Health"
        KITCHEN -> "Kitchen"
        LEARN -> "Learn"
        LOCATION -> "Location"
        CAR -> "Car"
        Sections.CUSTOMIZE -> "Customize tabs"
        Sections.JARVIS -> "Jarvis"
        Sections.TODAY -> "Today"
        Sections.HOME -> "Home"
        Sections.MONEY -> "Money"
        NOTIFICATIONS -> "Notifications"
        UPDATE -> "App update"
        CONNECTIONS -> "Verbindungen"
        else -> "Connection & pairing"
    }
}

private data class Entry(val title: String, val detail: String, val onClick: () -> Unit)

@Composable
fun MoreScreen(
    state: UiState,
    unpinned: List<Section>,
    open: (String) -> Unit,
    openDashboard: ((String) -> Unit)?,
    modifier: Modifier = Modifier,
    update: io.github.jarvis.companion.update.UpdateInfo? = null,
) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val entries = buildList {
        // Sections that are not pinned to the bottom bar, in the user's order.
        unpinned.forEach { sec ->
            add(Entry(sec.title, sec.detail) { if (sec.id == MorePage.DASHBOARD && openDashboard != null) openDashboard("/") else open(sec.id) })
        }
        add(Entry("Verbindungen", "Kalender, Gesundheit, Orte, Musik, Mail und mehr") { open(MorePage.CONNECTIONS) })
        if (openDashboard != null) add(Entry("Files", "Library and reports from Jarvis") { openDashboard("/files") })
        add(Entry("Customize tabs", "Choose what sits in the bottom bar") { open(Sections.CUSTOMIZE) })
        add(Entry("Make Jarvis your assistant", "Long-press power to talk · Samsung: Device assistance app") {
            io.github.jarvis.companion.assist.AssistSettings.open(ctx)
        })
        val installed = runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull() ?: "?"
        add(Entry("App-Version $installed", update?.let { "Update ${it.version} bereit" } ?: "Die App ist aktuell") { open(MorePage.UPDATE) })
        add(Entry("Notifications", "Background connection and alerts") { open(MorePage.NOTIFICATIONS) })
        add(Entry("Connection & pairing", if (state.status != null) "Connected · ${state.serverUrl ?: ""}" else "Status, VPN, unpair") {
            open(MorePage.CONNECTION)
        })
    }
    Column(modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        ScreenTitle("More", "Jarvis ${state.status?.version ?: ""}".trim())
        state.status?.takeIf { it.instanceName.isNotEmpty() }?.let { st ->
            Row(Modifier.padding(start = 16.dp, end = 16.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                GlowDot(Modifier.size(10.dp), color = st.instanceArgb?.let { Color(it) } ?: Jarvis.Accent)
                Text(
                    "  ${st.instanceName}",
                    style = MaterialTheme.typography.titleMedium,
                    color = st.instanceArgb?.let { Color(it) } ?: Jarvis.Text,
                )
            }
        }
        Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            entries.forEach { e ->
                GlassCard(Modifier.fillMaxWidth(), onClick = e.onClick) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(e.title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                            Text(e.detail, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1)
                        }
                        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = Jarvis.Accent)
                    }
                }
            }
        }
    }
}

/** A More sub-page with a back row; [content] scrolls unless [scroll] is false (the dashboard WebView). */
@Composable
fun MoreSubPage(title: String, onBack: (() -> Unit)?, modifier: Modifier = Modifier, scroll: Boolean = true, content: @Composable () -> Unit) {
    Column(modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            if (onBack != null) IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Jarvis.Accent) }
            Text(title, Modifier.padding(start = if (onBack == null) 12.dp else 0.dp), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
        }
        if (scroll) {
            Column(
                Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) { content() }
        } else {
            Column(Modifier.weight(1f).fillMaxWidth()) { content() }
        }
    }
}

@Composable
fun TabIconDot(selected: Boolean) {
    GlowDot(Modifier.size(if (selected) 14.dp else 10.dp), color = if (selected) Jarvis.Accent else Jarvis.TextMuted)
}

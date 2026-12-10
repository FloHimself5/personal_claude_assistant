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

    fun title(page: String) = when (page) {
        TOOLS -> "Tools"
        DASHBOARD -> "Dashboard"
        HEALTH -> "Health"
        KITCHEN -> "Kitchen"
        LEARN -> "Learn"
        LOCATION -> "Location"
        CAR -> "Car"
        NOTIFICATIONS -> "Notifications"
        else -> "Connection & pairing"
    }
}

private data class Entry(val title: String, val detail: String, val onClick: () -> Unit)

@Composable
fun MoreScreen(state: UiState, open: (String) -> Unit, openDashboard: ((String) -> Unit)?, modifier: Modifier = Modifier) {
    val features = state.status?.features.orEmpty()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val entries = buildList {
        add(Entry("Tools", "Everything Jarvis offers · pin to the main page") { open(MorePage.TOOLS) })
        if (openDashboard != null) {
            add(Entry("Dashboard", "Usage, jobs, errors, panels") { openDashboard("/") })
            add(Entry("Files", "Library and reports from Jarvis") { openDashboard("/files") })
        }
        if (features["kitchen"] == true) add(Entry("Kitchen", "Shopping list, stock, recipes, scan") { open(MorePage.KITCHEN) })
        add(Entry("Health", "Health Connect sync and trends") { open(MorePage.HEALTH) })
        if (features["location"] != false) add(Entry("Location", "Tracking, zones, pause") { open(MorePage.LOCATION) })
        if (features["parking"] == true) add(Entry("Car", "Bluetooth car, parking spot") { open(MorePage.CAR) })
        add(Entry("Make Jarvis your assistant", "Long-press power to talk · Samsung: Device assistance app") {
            io.github.jarvis.companion.assist.AssistSettings.open(ctx)
        })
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
fun MoreSubPage(title: String, onBack: () -> Unit, modifier: Modifier = Modifier, scroll: Boolean = true, content: @Composable () -> Unit) {
    Column(modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Jarvis.Accent) }
            Text(title, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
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

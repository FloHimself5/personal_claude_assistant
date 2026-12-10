package io.github.jarvis.companion.ui.tools

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.ui.GlassCard
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.MonoLabel
import io.github.jarvis.companion.ui.glass
import io.github.jarvis.companion.ui.ScreenTitle

/** The Tools page: search, grouped tiles with a pin toggle, and the tools this server does not offer (collapsed). */
@Composable
fun ToolsScreen(
    features: Map<String, Boolean>,
    pins: ToolPinStore,
    onOpen: (Tool) -> Unit,
    modifier: Modifier = Modifier,
) {
    var query by rememberSaveable { mutableStateOf("") }
    var showOff by rememberSaveable { mutableStateOf(false) }
    fun match(t: Tool) = query.isBlank() || t.name.contains(query, true) || t.description.contains(query, true)
    val on = ToolRegistry.visible(features).filter(::match)
    val off = ToolRegistry.unavailable(features).filter(::match)
    Column(modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        ScreenTitle("Tools", "Everything Jarvis offers · 📌 pins to the main page")
        OutlinedTextField(
            query,
            { query = it },
            Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
            placeholder = { Text("Search tools", color = Jarvis.TextMuted) },
            singleLine = true,
            keyboardOptions = KeyboardOptions.Default,
        )
        Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            ToolGroup.entries.forEach { g ->
                val items = on.filter { it.group == g }
                if (items.isEmpty()) return@forEach
                MonoLabel(g.title.uppercase(), Modifier.padding(top = 10.dp))
                items.forEach { t ->
                    ToolTile(t, ToolPins.isPinned(pins.stored, features, t.id), true, { onOpen(t) }) { pins.toggle(t.id, features) }
                }
            }
            if (on.isEmpty() && off.isEmpty()) Text("No tool matches.", color = Jarvis.TextMuted, modifier = Modifier.padding(top = 12.dp))
            if (off.isNotEmpty()) {
                Text(
                    (if (showOff) "▾ " else "▸ ") + "Not available on this server (${off.size})",
                    Modifier.fillMaxWidth().clickable { showOff = !showOff }.padding(vertical = 14.dp),
                    color = Jarvis.TextMuted,
                    style = MaterialTheme.typography.bodyMedium,
                )
                if (showOff) off.forEach { ToolTile(it, false, false, {}, {}) }
            }
        }
    }
}

@Composable
private fun ToolTile(tool: Tool, pinned: Boolean, enabled: Boolean, onOpen: () -> Unit, onPin: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), onClick = if (enabled) onOpen else null) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(tool.icon, style = MaterialTheme.typography.headlineSmall, modifier = Modifier.width(40.dp))
            Column(Modifier.weight(1f)) {
                Text(tool.name, style = MaterialTheme.typography.titleMedium, color = if (enabled) Jarvis.Text else Jarvis.TextMuted)
                Text(tool.description, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1)
            }
            if (enabled) {
                Text(
                    "📌",
                    Modifier.clickable(onClick = onPin).padding(8.dp),
                    style = MaterialTheme.typography.titleLarge,
                    color = if (pinned) Jarvis.Accent else Jarvis.TextMuted,
                )
            }
        }
    }
}

/** The "Pinned" row under the orb: compact tiles, long-press for unpin / move, and an "All tools" tile at the end. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun PinnedRow(
    features: Map<String, Boolean>,
    pins: ToolPinStore,
    onOpen: (Tool) -> Unit,
    onAll: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val tools = pins.pinned(features)
    Row(
        modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        tools.forEachIndexed { i, t ->
            var menu by remember { mutableStateOf(false) }
            Box {
                CompactTile(t.icon, t.name, Modifier.combinedClickable(onClick = { onOpen(t) }, onLongClick = { menu = true }))
                DropdownMenu(menu, { menu = false }, containerColor = Jarvis.Panel) {
                    if (i > 0) DropdownMenuItem({ Text("Move left") }, { menu = false; pins.move(t.id, -1, features) })
                    if (i < tools.lastIndex) DropdownMenuItem({ Text("Move right") }, { menu = false; pins.move(t.id, 1, features) })
                    DropdownMenuItem({ Text("Unpin") }, { menu = false; pins.toggle(t.id, features) })
                }
            }
        }
        CompactTile("⊞", "All tools", Modifier.clickable(onClick = onAll))
    }
}

@Composable
private fun CompactTile(icon: String, label: String, modifier: Modifier) {
    Column(
        modifier.width(76.dp).glass().padding(vertical = 8.dp, horizontal = 4.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(icon, style = MaterialTheme.typography.titleLarge)
        Text(label, style = MaterialTheme.typography.labelSmall, color = Jarvis.Text, maxLines = 1)
    }
}

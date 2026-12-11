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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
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
    val ctx = LocalContext.current
    fun match(t: Tool) = query.isBlank() || t.localName(ctx).contains(query, true) || t.localDescription(ctx).contains(query, true) || t.name.contains(query, true)
    val on = ToolRegistry.visible(features, pins.admin).filter(::match)
    val off = ToolRegistry.unavailable(features, pins.admin).filter(::match)
    Column(modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        ScreenTitle(stringResource(R.string.tools_title), stringResource(R.string.tools_kicker))
        OutlinedTextField(
            query,
            { query = it },
            Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
            placeholder = { Text(stringResource(R.string.tools_search), color = Jarvis.TextMuted) },
            singleLine = true,
            keyboardOptions = KeyboardOptions.Default,
        )
        Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            ToolGroup.entries.forEach { g ->
                val items = on.filter { it.group == g }
                if (items.isEmpty()) return@forEach
                MonoLabel(stringResource(g.titleRes()).uppercase(), Modifier.padding(top = 10.dp))
                items.forEach { t ->
                    ToolTile(t, ToolPins.isPinned(pins.stored, features, t.id, pins.admin), true, { onOpen(t) }) { pins.toggle(t.id, features) }
                }
            }
            if (on.isEmpty() && off.isEmpty()) Text(stringResource(R.string.tools_none), color = Jarvis.TextMuted, modifier = Modifier.padding(top = 12.dp))
            if (off.isNotEmpty()) {
                Text(
                    (if (showOff) "▾ " else "▸ ") + stringResource(R.string.tools_unavailable, off.size),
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
                val ctx = LocalContext.current
                Text(tool.localName(ctx), style = MaterialTheme.typography.titleMedium, color = if (enabled) Jarvis.Text else Jarvis.TextMuted)
                Text(tool.localDescription(ctx), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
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
                CompactTile(t.icon, t.localName(LocalContext.current), Modifier.combinedClickable(onClick = { onOpen(t) }, onLongClick = { menu = true }))
                DropdownMenu(menu, { menu = false }, containerColor = Jarvis.Panel) {
                    if (i > 0) DropdownMenuItem({ Text(stringResource(R.string.tools_move_left)) }, { menu = false; pins.move(t.id, -1, features) })
                    if (i < tools.lastIndex) DropdownMenuItem({ Text(stringResource(R.string.tools_move_right)) }, { menu = false; pins.move(t.id, 1, features) })
                    DropdownMenuItem({ Text(stringResource(R.string.tools_unpin)) }, { menu = false; pins.toggle(t.id, features) })
                }
            }
        }
        CompactTile("⊞", stringResource(R.string.tools_all), Modifier.clickable(onClick = onAll))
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

/** Localized texts of a tool: string resources `tool_<id>_name` / `_desc`, falling back to the registry's English. */
private fun Tool.text(ctx: android.content.Context, suffix: String, fallback: String): String {
    val res = ctx.resources.getIdentifier("tool_${id}_$suffix", "string", ctx.packageName)
    return if (res != 0) ctx.getString(res) else fallback
}

fun Tool.localName(ctx: android.content.Context) = text(ctx, "name", name)

fun Tool.localDescription(ctx: android.content.Context) = text(ctx, "desc", description)

private fun ToolGroup.titleRes(): Int = when (this) {
    ToolGroup.DAILY -> R.string.tools_g_daily
    ToolGroup.HOME_KITCHEN -> R.string.tools_g_home
    ToolGroup.ON_THE_MOVE -> R.string.tools_g_move
    ToolGroup.JARVIS -> R.string.tools_g_jarvis
}

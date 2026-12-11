package io.github.jarvis.companion.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.QuickAction
import io.github.jarvis.companion.data.QuickActions
import io.github.jarvis.companion.data.Suggestion
import io.github.jarvis.companion.ui.tools.Tool
import io.github.jarvis.companion.ui.tools.ToolPinStore
import io.github.jarvis.companion.ui.tools.ToolPins
import io.github.jarvis.companion.ui.tools.ToolRegistry
import io.github.jarvis.companion.ui.tools.localDescription
import io.github.jarvis.companion.ui.tools.localName

/** Everything the Jarvis tab's command sheet and suggestion chips need from the host (CompanionApp). */
class CommandHost(
    val features: Map<String, Boolean>,
    val pins: ToolPinStore,
    val onTool: (Tool) -> Unit,
    val onAllTools: () -> Unit,
    val onSend: (String) -> Unit,
    val onPrefill: (String) -> Unit,
    val onSheet: (ToolSheet) -> Unit = {},
) {
    /** Runs a contextual [Suggestion]: its tool, else its command or localized prompt. */
    fun run(s: Suggestion, ctx: android.content.Context) {
        val tool = s.toolId?.let(ToolRegistry::find)
        when {
            tool != null -> onTool(tool)
            s.command.isNotBlank() -> onSend(s.command)
            s.promptRes != 0 -> onSend(ctx.getString(s.promptRes))
        }
    }
}

/**
 * The ⊞ command sheet: quick actions, pinned tools, all tools (searchable) and a mode to edit the pins.
 * Opens from the chat input bar; every action closes it.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class, ExperimentalFoundationApi::class)
@Composable
fun CommandSheet(host: CommandHost, onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val strings = ctx.appStrings()
    var editing by rememberSaveable { mutableStateOf(false) }
    var query by rememberSaveable { mutableStateOf("") }
    val pinned = host.pins.pinned(host.features)
    fun match(t: Tool) = query.isBlank() || t.localName(ctx).contains(query, true) || t.localDescription(ctx).contains(query, true)
    val all = ToolRegistry.visible(host.features, host.pins.admin).filter(::match)
    fun act(block: () -> Unit) { onDismiss(); block() }

    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 16.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.cmd_title), Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
                TextButton({ editing = !editing }) {
                    Text(stringResource(if (editing) R.string.cmd_done else R.string.cmd_edit), color = Jarvis.Accent)
                }
            }
            MonoLabel(stringResource(R.string.cmd_quick).uppercase(), Modifier.padding(top = 4.dp, bottom = 6.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                QuickActions.DEFAULT.forEach { q ->
                    val tool = if (q.kind == QuickAction.Kind.TOOL) ToolRegistry.find(q.value) else null
                    if (q.kind == QuickAction.Kind.TOOL && tool == null) return@forEach
                    Pill(
                        tool?.localName(ctx) ?: stringResource(q.labelRes),
                        onLongClick = q.longSend.takeIf { it.isNotBlank() }?.let { cmd -> { act { host.onSend(cmd) } } },
                    ) {
                        act {
                            when (q.kind) {
                                QuickAction.Kind.TOOL -> tool?.let(host.onTool)
                                QuickAction.Kind.SEND -> host.onSend(q.text(strings))
                                QuickAction.Kind.PREFILL -> host.onPrefill(q.text(strings))
                                QuickAction.Kind.SHEET -> ToolSheet.of(q.value)?.let(host.onSheet)
                            }
                        }
                    }
                }
            }
            MonoLabel(stringResource(R.string.cmd_pinned).uppercase(), Modifier.padding(top = 16.dp, bottom = 6.dp))
            if (pinned.isEmpty()) {
                Text(stringResource(R.string.cmd_no_pins), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                pinned.forEachIndexed { i, t ->
                    Row(Modifier.glass().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        if (editing && i > 0) {
                            Text("‹", Modifier.clickable { host.pins.move(t.id, -1, host.features) }.padding(8.dp), color = Jarvis.TextMuted)
                        }
                        Text(
                            t.icon + " " + t.localName(ctx),
                            Modifier.clickable { if (editing) host.pins.toggle(t.id, host.features) else act { host.onTool(t) } }.padding(horizontal = 8.dp, vertical = 10.dp),
                            color = Jarvis.Text,
                            style = MaterialTheme.typography.labelLarge,
                        )
                        if (editing) {
                            if (i < pinned.lastIndex) {
                                Text("›", Modifier.clickable { host.pins.move(t.id, 1, host.features) }.padding(8.dp), color = Jarvis.TextMuted)
                            }
                            Text("✕", Modifier.clickable { host.pins.toggle(t.id, host.features) }.padding(8.dp), color = Jarvis.Warn)
                        }
                    }
                }
            }
            if (editing && pinned.size >= ToolPins.MAX) {
                Text(stringResource(R.string.cmd_pins_full, ToolPins.MAX), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 6.dp))
            }
            Row(Modifier.fillMaxWidth().padding(top = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                MonoLabel(stringResource(R.string.cmd_all).uppercase(), Modifier.weight(1f))
                TextButton({ act(host.onAllTools) }) { Text("⊞", color = Jarvis.Accent) }
            }
            OutlinedTextField(
                query, { query = it }, Modifier.fillMaxWidth(),
                placeholder = { Text(stringResource(R.string.tools_search), color = Jarvis.TextMuted) },
                singleLine = true,
            )
            all.forEach { t ->
                val isPinned = pinned.any { it.id == t.id }
                Row(
                    Modifier.fillMaxWidth().clickable { if (editing) host.pins.toggle(t.id, host.features) else act { host.onTool(t) } }.padding(vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(t.icon, Modifier.width(36.dp), style = MaterialTheme.typography.titleLarge)
                    Column(Modifier.weight(1f)) {
                        Text(t.localName(ctx), color = Jarvis.Text, style = MaterialTheme.typography.titleSmall)
                        Text(t.localDescription(ctx), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, maxLines = 1)
                    }
                    if (editing || isPinned) Text("📌", Modifier.padding(8.dp), color = if (isPinned) Jarvis.Accent else Jarvis.TextMuted)
                }
            }
        }
    }
}

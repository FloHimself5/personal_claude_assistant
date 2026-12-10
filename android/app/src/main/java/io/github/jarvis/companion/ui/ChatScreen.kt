package io.github.jarvis.companion.ui

import android.content.Intent
import android.net.Uri
import android.text.format.Formatter
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Card as MsgCard
import io.github.jarvis.companion.data.FileRef
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.notify.AppVisibility
import io.github.jarvis.companion.notify.Notifier
import androidx.lifecycle.compose.LifecycleResumeEffect

@Composable
fun ChatScreen(state: UiState, vm: AppViewModel, modifier: Modifier = Modifier) {
    var input by rememberSaveable { mutableStateOf("") }
    val list = rememberLazyListState()
    val last = state.messages.lastOrNull()

    val ctx = LocalContext.current
    // No notifications while the chat is on screen; clear the ones already shown.
    LifecycleResumeEffect(Unit) {
        AppVisibility.chatVisible = true
        Notifier.clearMessages(ctx)
        onPauseOrDispose { AppVisibility.chatVisible = false }
    }

    // Follow new messages and streaming edits, unless a notification asked for a specific message.
    LaunchedEffect(state.messages.size, last?.text, state.openMessageId) {
        val target = state.openMessageId
        if (target != null) {
            val i = state.messages.indexOfFirst { it.id == target }
            if (i >= 0) {
                list.scrollToItem(i + 1) // +1: the "load earlier" header item
                vm.messageOpened()
                return@LaunchedEffect
            } // not loaded yet: show the newest until it arrives
        }
        if (state.messages.isNotEmpty()) list.animateScrollToItem(state.messages.size)
    }

    Column(modifier.fillMaxSize().imePadding()) {
        if (!state.connected) LinearProgressIndicator(Modifier.fillMaxWidth())
        LazyColumn(
            state = list,
            modifier = Modifier.weight(1f).fillMaxWidth(),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            item {
                if (state.hasMore && state.messages.isNotEmpty()) {
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        TextButton(onClick = { vm.loadOlder() }) { Text("Load earlier messages") }
                    }
                }
            }
            items(state.messages, key = { it.id }) { MessageRow(it, vm) }
            if (state.typing) item { Text("Jarvis is working…", style = MaterialTheme.typography.labelMedium) }
        }
        Row(Modifier.fillMaxWidth().padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = input,
                onValueChange = { input = it },
                placeholder = { Text("Message Jarvis") },
                modifier = Modifier.weight(1f),
                maxLines = 5,
            )
            IconButton(onClick = { vm.send(input); input = "" }, enabled = input.isNotBlank()) {
                Icon(Icons.AutoMirrored.Filled.Send, contentDescription = "Send")
            }
        }
    }
}

@Composable
private fun MessageRow(m: Message, vm: AppViewModel) {
    val colors = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth(), horizontalAlignment = if (m.isUser) Alignment.End else Alignment.Start) {
        val card = m.card
        if (card != null) {
            CardView(card, m, vm)
        } else {
            Surface(
                color = if (m.isUser) colors.primaryContainer else colors.surfaceVariant,
                shape = MaterialTheme.shapes.large,
                modifier = Modifier.widthIn(max = 340.dp),
            ) {
                Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
                    if (m.text.isNotEmpty()) MarkdownText(m.text)
                    m.files.forEach { FileLink(it, vm) }
                    if (m.pending) Text("sending…", style = MaterialTheme.typography.labelSmall)
                }
            }
        }
        if (m.actionsOpen && m.actions.isNotEmpty()) ButtonRow(m.actions, m, vm)
    }
}

@Composable
private fun MarkdownText(text: String) {
    val colors = MaterialTheme.colorScheme
    val annotated = remember(text, colors) { markdownToAnnotated(text, colors.primary, colors.surfaceContainerHighest) }
    SelectionContainer { Text(annotated, style = MaterialTheme.typography.bodyLarge) }
}

@Composable
private fun CardView(card: MsgCard, m: Message, vm: AppViewModel) {
    val colors = MaterialTheme.colorScheme
    val accent = when (card.accent) {
        "attention" -> Color(0xFFF9A825)
        "ok" -> Color(0xFF2E7D32)
        "error" -> colors.error
        else -> colors.outlineVariant
    }
    Card(
        border = BorderStroke(2.dp, accent),
        colors = CardDefaults.cardColors(containerColor = colors.surfaceContainer),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (card.title.isNotEmpty()) Text(card.title, style = MaterialTheme.typography.titleMedium)
            if (card.subtitle.isNotEmpty()) Text(card.subtitle, style = MaterialTheme.typography.bodySmall)
            card.sections.forEach { s ->
                if (s.heading.isNotEmpty()) Text(s.heading, fontWeight = FontWeight.SemiBold)
                s.lines.forEach { MarkdownText(it) }
            }
            m.files.forEach { FileLink(it, vm) }
            val buttons = card.buttons.filter { it.url.isNotEmpty() || m.actionsOpen }
            if (buttons.isNotEmpty()) ButtonRow(buttons, m, vm)
            if (card.footer.isNotEmpty()) Text(card.footer, style = MaterialTheme.typography.labelSmall)
        }
    }
}

@Composable
private fun ButtonRow(buttons: List<Button>, m: Message, vm: AppViewModel) {
    val ctx = LocalContext.current
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        buttons.forEach { b ->
            if (b.url.isNotEmpty()) {
                OutlinedButton(onClick = { openUrl(ctx, b.url) }) { Text(b.label) }
            } else {
                FilledTonalButton(onClick = { vm.tapAction(m, b.actionId.ifEmpty { b.label }) }) { Text(b.label) }
            }
        }
    }
}

@Composable
private fun FileLink(f: FileRef, vm: AppViewModel) {
    val ctx = LocalContext.current
    val label = "${f.name} (${Formatter.formatShortFileSize(ctx, f.size)})"
    if (f.url == null) {
        Text(label, style = MaterialTheme.typography.bodySmall)
    } else {
        TextButton(onClick = { openUrl(ctx, vm.fileUrl(f.url)) }) { Text(label) }
    }
}

private fun openUrl(ctx: android.content.Context, url: String) {
    try {
        ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
    } catch (_: android.content.ActivityNotFoundException) {
    }
}

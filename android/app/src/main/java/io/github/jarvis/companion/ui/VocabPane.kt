package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.data.VocabCard
import io.github.jarvis.companion.data.VocabLogic

private fun statusColor(status: String): Color = when (status) {
    "due" -> Jarvis.Accent
    "known" -> Jarvis.Ok
    "learning" -> Jarvis.Warn
    else -> Jarvis.TextMuted
}

@Composable
private fun VocabChip(text: String, selected: Boolean, onClick: () -> Unit) {
    Box(Modifier.heightIn(min = 48.dp).clickable(onClick = onClick), Alignment.Center) {
        Box(
            Modifier.clip(Jarvis.Pill).background(if (selected) Jarvis.Accent.copy(alpha = 0.22f) else Color.Transparent, Jarvis.Pill)
                .border(1.dp, if (selected) Jarvis.Accent else Jarvis.BorderSoft, Jarvis.Pill).padding(horizontal = 14.dp, vertical = 8.dp),
        ) {
            Text(text, color = if (selected) Jarvis.Text else Jarvis.TextMuted, style = MaterialTheme.typography.labelLarge, maxLines = 1)
        }
    }
}

/** The Vokabeln tab: search, status and source chips, a calm lazy list, a detail sheet and a select mode. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun VocabPane(ui: LearnUi, learn: LearnController, speak: (String) -> Unit, modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf<VocabCard?>(null) }
    val base = ui.settings?.baseLanguage ?: "de"
    val page = ui.vocab
    val selecting = ui.selected.isNotEmpty()
    Column(modifier) {
        Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    if (selecting) stringResource(R.string.ui_vocab_selected, ui.selected.size) else stringResource(R.string.ui_tab_vocab),
                    Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text,
                )
                if (selecting) {
                    Pill(stringResource(R.string.ui_cancel_selection)) { learn.clearSelection() }
                } else {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                        MonoLabel("FR +")
                        VocabLogic.LANGS.forEach { (code, label) ->
                            Pill(label, strong = base == code, enabled = ui.settings != null) {
                                ui.settings?.let { learn.saveSettings(it.copy(baseLanguage = code)) }
                            }
                        }
                    }
                }
            }
            OutlinedTextField(
                ui.query, learn::setQuery, Modifier.fillMaxWidth(), placeholder = { Text(stringResource(R.string.ui_search)) }, singleLine = true,
                keyboardOptions = KeyboardOptions.Default,
            )
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                VocabChip(stringResource(R.string.ui_vocab_all, VocabLogic.allCount(page)), ui.status == null) { learn.setStatus(null) }
                VocabLogic.STATUSES.forEach { (key, labelId) ->
                    VocabChip("${stringResource(labelId)} ${page?.statusCounts?.get(key) ?: 0}", ui.status == key) { learn.setStatus(if (ui.status == key) null else key) }
                }
            }
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                VocabLogic.SOURCES.forEach { (key, labelId) ->
                    VocabChip("${stringResource(labelId)} ${page?.sourceCounts?.get(key) ?: 0}", ui.source == key) { learn.setSource(key) }
                }
            }
        }
        val listState = rememberLazyListState()
        val nearEnd by remember {
            androidx.compose.runtime.derivedStateOf {
                val info = listState.layoutInfo
                info.totalItemsCount > 0 && (info.visibleItemsInfo.lastOrNull()?.index ?: -1) >= info.totalItemsCount - 5
            }
        }
        LaunchedEffect(nearEnd, ui.words.size) { if (nearEnd) learn.loadVocab(append = true) }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when {
                ui.words.isEmpty() && ui.vocabLoading -> MonoLabel(stringResource(R.string.ui_loading), Modifier.padding(16.dp))
                ui.words.isEmpty() -> Text(stringResource(R.string.ui_no_words_found), Modifier.padding(16.dp), color = Jarvis.TextMuted)
                else -> LazyColumn(state = listState, contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 16.dp, vertical = 8.dp)) {
                    items(ui.words, key = { it.id }) { c ->
                        VocabRow(c, base, c.id in ui.selected, selecting, onTap = { if (selecting) learn.toggleSelect(c.id) else open = c }, onLong = { learn.toggleSelect(c.id) })
                    }
                }
            }
        }
        if (selecting) {
            Pill(VocabLogic.practiceLabel(ui.selected.size, LocalContext.current.appStrings()), Modifier.fillMaxWidth().padding(16.dp), strong = true) { learn.practiceSelected() }
        }
    }
    open?.let { c -> VocabSheet(c, base, speak, close = { open = null }, practice = { open = null; learn.practice(setOf(c.id)) }) }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun VocabRow(c: VocabCard, base: String, selected: Boolean, selecting: Boolean, onTap: () -> Unit, onLong: () -> Unit) {
    val haptic = LocalHapticFeedback.current
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(Jarvis.Card)
            .background(if (selected) Jarvis.Accent.copy(alpha = 0.14f) else Color.Transparent)
            .combinedClickable(onClick = onTap, onLongClick = { haptic.performHapticFeedback(HapticFeedbackType.LongPress); onLong() })
            .padding(horizontal = 8.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(c.front, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold, color = Jarvis.Text)
            Text(VocabLogic.primary(c, base), style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)
            VocabLogic.secondary(c, base).takeIf { it.isNotEmpty() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted.copy(alpha = 0.6f))
            }
        }
        if (selecting) {
            Text(if (selected) "✓" else "○", color = if (selected) Jarvis.Accent else Jarvis.TextMuted, modifier = Modifier.padding(start = 8.dp))
        } else {
            Box(Modifier.padding(start = 8.dp).size(9.dp).background(statusColor(c.status), CircleShape))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun VocabSheet(c: VocabCard, base: String, speak: (String) -> Unit, close: () -> Unit, practice: () -> Unit) {
    val strs = LocalContext.current.appStrings()
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(c.front, Modifier.weight(1f), style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold, color = Jarvis.Text)
                Pill("🔊") { speak(c.front) }
            }
            val order = if (base == "en") listOf("EN" to c.en, "DE" to c.de) else listOf("DE" to c.de, "EN" to c.en)
            order.forEach { (label, text) ->
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                    MonoLabel(label, Modifier.size(width = 28.dp, height = 18.dp))
                    Text(text.ifEmpty { "–" }, style = MaterialTheme.typography.titleMedium, color = if (label == order.first().first) Jarvis.Accent else Jarvis.TextMuted)
                }
            }
            if (c.example.isNotEmpty()) {
                Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(c.example, Modifier.weight(1f), color = Jarvis.Text)
                    Pill("🔊") { speak(c.example) }
                }
            }
            Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(9.dp).background(statusColor(c.status), CircleShape))
                Text(
                    VocabLogic.statusLabel(c.status, strs) + " · " + VocabLogic.sourceLabel(c.source, strs) + " · " + stringResource(R.string.ui_vocab_reviews, c.reviews),
                    style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
                )
            }
            Pill(stringResource(R.string.ui_practise_these), Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 24.dp), strong = true) { practice() }
        }
    }
}

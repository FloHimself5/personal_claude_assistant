package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.BriefHero
import io.github.jarvis.companion.data.BriefLogic
import io.github.jarvis.companion.data.BriefSection
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.LocalTime

data class BriefUi(val hero: BriefHero? = null, val sent: Boolean = false)

/** The brief on the Today screen: loads `/briefing/today`, re-checks the leave-by while its countdown runs, saves section prefs. */
class BriefController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _state = MutableStateFlow(BriefUi())
    val state: StateFlow<BriefUi> = _state

    fun refresh(live: Boolean = false) {
        val a = api() ?: return
        scope.launch {
            // a server without the brief2 style answers with items only: no hero then
            runCatching { a.briefing(refresh = live) }.onSuccess { h ->
                _state.update { it.copy(hero = h.takeIf { x -> x.leads.isNotEmpty() || x.sections.isNotEmpty() }) }
            }
        }
    }

    /** Long-press menu: [mode] is one of normal / less / notable / off (applies from the next brief; hides at once). */
    fun setMode(section: String, mode: String) {
        val a = api() ?: return
        scope.launch {
            // from a chat card the hero may not be loaded yet: read the current prefs first
            val hero = _state.value.hero ?: runCatching { a.briefing() }.getOrNull() ?: return@launch
            val prefs = (hero.prefs + (section to mode)).filterValues { it != "normal" }
            _state.update { it.copy(hero = it.hero?.copy(prefs = prefs) ?: hero.copy(prefs = prefs)) }
            runCatching { a.briefingSetPrefs(prefs) }
        }
    }

    fun opened(section: String) {
        val a = api() ?: return
        scope.launch { runCatching { a.briefingOpened(section) } }
    }

    fun tomorrow(text: String) {
        val a = api() ?: return
        scope.launch {
            runCatching { a.briefingTomorrow(text) }.onSuccess {
                _state.update { it.copy(sent = true, hero = it.hero?.copy(tomorrow = text)) }
            }
        }
    }

    fun clear() = _state.update { BriefUi() }
}

/** The minute, ticking every 30 s (lead lines stop being shown once their moment passes). */
@Composable
private fun rememberMinute(): LocalTime {
    var minute by remember { mutableLongStateOf(System.currentTimeMillis() / 60_000) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(30_000)
            minute = System.currentTimeMillis() / 60_000
        }
    }
    return remember(minute) { LocalTime.now() }
}

@Composable
private fun editionLabel(edition: String): String = when (edition) {
    "evening" -> "TONIGHT"
    "travel" -> "TRAVEL DAY"
    else -> stringResource(R.string.md_brief_title)
}

/**
 * My day's compact brief: the edition and the first lead line still relevant; a tap opens the full brief in a sheet.
 * Nothing when there is no brief. The leave-by countdown lives on the leave card, not here.
 */
@Composable
fun BriefLine(brief: BriefController, onOpen: () -> Unit, modifier: Modifier = Modifier) {
    val ui by brief.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { brief.refresh() }
    val hero = ui.hero ?: return
    val now = rememberMinute()
    val lead = BriefLogic.active(hero, now).firstOrNull()?.text ?: hero.leads.firstOrNull()?.text
    GlassCard(modifier.fillMaxWidth(), padding = 12.dp, onClick = onOpen) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                MonoLabel(editionLabel(hero.edition), color = Jarvis.Accent)
                if (lead != null) {
                    Text(lead, style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
            }
            MonoLabel(stringResource(R.string.md_brief), Modifier.padding(start = 8.dp))
        }
    }
}

/** The full brief (bottom sheet body): lead lines, sections, closing line, "for tomorrow". */
@Composable
fun BriefSheetBody(brief: BriefController) {
    val ui by brief.state.collectAsStateWithLifecycle()
    val hero = ui.hero ?: return
    val now = rememberMinute()
    val leads = BriefLogic.active(hero, now)
    Column(verticalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.animateContentSize(tween(motionMs(200)))) {
        MonoLabel(editionLabel(hero.edition), color = Jarvis.Accent)
        leads.firstOrNull()?.let { Text(it.text, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text) }
        leads.drop(1).forEach { Text(it.text, style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted) }
        hero.sections.forEach { s ->
            BriefSectionView(s, hero.prefs[s.key], onMode = { brief.setMode(s.key, it) }, onOpened = { brief.opened(s.key) })
        }
        if (hero.closing.isNotEmpty()) Text(hero.closing, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        ForTomorrow(hero.tomorrow, ui.sent) { brief.tomorrow(it) }
    }
}


/** A collapsible brief section: tap expands (and counts as an open), long-press opens the "less / only when notable / off" menu. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun BriefSectionView(
    s: BriefSection,
    mode: String?,
    onMode: (String) -> Unit,
    onOpened: () -> Unit,
    startOpen: Boolean = false,
) {
    var open by rememberSaveable(s.key) { mutableStateOf(startOpen) }
    var menu by remember { mutableStateOf(false) }
    val haptic = LocalHapticFeedback.current
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier
                .fillMaxWidth()
                .combinedClickable(
                    onClick = { open = !open; if (open) onOpened() },
                    onLongClick = { haptic.performHapticFeedback(HapticFeedbackType.LongPress); menu = true },
                )
                .padding(vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                (if (open) "▾ " else "▸ ") + s.heading,
                Modifier.weight(1f),
                style = MaterialTheme.typography.titleSmall,
                color = Jarvis.Accent,
            )
            if (mode != null && mode != "normal") MonoLabel(BriefLogic.modeLabel(mode).uppercase())
            if (!open) MonoLabel("${s.lines.size}")
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            BriefLogic.MODES.forEach { (m, label) ->
                DropdownMenuItem(text = { Text(label) }, onClick = { menu = false; onMode(m) })
            }
        }
        if (open) {
            s.lines.forEach { Text(it, style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text, modifier = Modifier.padding(start = 12.dp, bottom = 2.dp)) }
            if (s.why.isNotEmpty()) Text(stringResource(R.string.ui_why, s.why), Modifier.padding(start = 12.dp, top = 2.dp), style = MaterialTheme.typography.labelSmall, color = Jarvis.TextMuted)
        }
    }
}

@Composable
fun ForTomorrow(current: String?, sent: Boolean, onSend: (String) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedTextField(
            value = text,
            onValueChange = { text = it.take(300) },
            modifier = Modifier.weight(1f),
            singleLine = true,
            placeholder = { Text(if (sent && current != null) "Noted: $current" else "For tomorrow…") },
        )
        Pill(stringResource(R.string.ui_note), enabled = text.isNotBlank()) { onSend(text.trim()); text = "" }
    }
}

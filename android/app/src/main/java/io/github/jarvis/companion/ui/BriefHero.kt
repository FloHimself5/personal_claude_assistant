package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AddCircle
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.Email
import androidx.compose.material.icons.filled.Favorite
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.ShoppingCart
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.runtime.DisposableEffect
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import android.speech.tts.TextToSpeech
import io.github.jarvis.companion.data.AsOfLogic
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
import io.github.jarvis.companion.data.BriefSwitches
import io.github.jarvis.companion.data.BriefTodo
import io.github.jarvis.companion.data.Cached
import io.github.jarvis.companion.data.OfflineCache
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.LocalTime

data class BriefUi(
    val hero: BriefHero? = null,
    val sent: Boolean = false,
    /** Cached copy shown because the server was unreachable; [asOf] is its fetch time. */
    val stale: Boolean = false,
    val asOf: Long = 0L,
    /** Today's spoken brief ("" = none yet: the "Read it to me" button stays hidden). */
    val spoken: String = "",
    val switches: BriefSwitches = BriefSwitches(emptyList(), emptyMap()),
    /** A "for tomorrow" line that did not go through: it is put back into its field. */
    val unsent: String? = null,
)

/** The brief on the Today screen: loads `/briefing/today` (cached for offline), re-checks the leave-by, saves section prefs and switches. */
class BriefController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val cache: OfflineCache? = null,
    private val onError: (Exception) -> Unit = {},
) {
    private val _state = MutableStateFlow(BriefUi())
    val state: StateFlow<BriefUi> = _state

    fun refresh(live: Boolean = false) {
        val a = api() ?: return
        scope.launch {
            // a server without the brief2 style answers with items only: no hero then
            runCatching {
                if (cache != null) {
                    cache.cached(KEY, 0, force = true, parse = BriefLogic::parse) { a.briefingRaw(refresh = live) }
                } else {
                    Cached(a.briefing(refresh = live), 0L, false)
                }
            }.onSuccess { c ->
                val h = c.value
                _state.update { it.copy(hero = h.takeIf { x -> x.leads.isNotEmpty() || x.sections.isNotEmpty() || x.context.isNotEmpty() }, stale = c.stale, asOf = c.asOf) }
            }
            runCatching { a.briefingSpoken() }.onSuccess { t -> _state.update { it.copy(spoken = t.trim()) } }
        }
    }

    /** A todo ticked in the card: it leaves the card at once (the caller sends the tick through the todos path). */
    fun tickTodo(id: Int) = _state.update { st -> st.copy(hero = st.hero?.let { BriefLogic.withoutTodo(it, id) }) }

    fun loadSwitches() {
        val a = api() ?: return
        scope.launch {
            runCatching { BriefLogic.parseSwitches(a.briefingSwitches()) }.onSuccess { sw -> _state.update { it.copy(switches = sw) } }
        }
    }

    /** Flips one section switch at once; if the server refuses (or is away) the switch goes back. */
    fun setSwitch(key: String, on: Boolean) {
        val a = api() ?: return
        _state.update { it.copy(switches = BriefLogic.withSwitch(it.switches, key, on)) }
        scope.launch {
            try {
                a.briefingSetSwitch(key, on)
            } catch (e: Exception) {
                _state.update { it.copy(switches = BriefLogic.withSwitch(it.switches, key, !on)) }
                onError(e)
            }
        }
    }

    companion object {
        const val KEY = "briefing/today"
    }

    /** Long-press menu: [mode] is one of normal / less / notable / off (applies from the next brief; hides at once). */
    fun setMode(section: String, mode: String) {
        val a = api() ?: return
        scope.launch {
            // from a chat card the hero may not be loaded yet: read the current prefs first
            val hero = try { _state.value.hero ?: a.briefing() } catch (e: Exception) { return@launch onError(e) }
            val prefs = (hero.prefs + (section to mode)).filterValues { it != "normal" }
            _state.update { it.copy(hero = it.hero?.copy(prefs = prefs) ?: hero.copy(prefs = prefs)) }
            try {
                a.briefingSetPrefs(prefs)
            } catch (e: Exception) {
                _state.update { it.copy(hero = it.hero?.copy(prefs = hero.prefs)) } // back to what the server has
                onError(e)
            }
        }
    }

    fun opened(section: String) {
        val a = api() ?: return
        scope.launch { runCatching { a.briefingOpened(section) } }
    }

    fun tomorrow(text: String) {
        val a = api() ?: return
        scope.launch {
            _state.update { it.copy(unsent = null) }
            try {
                a.briefingTomorrow(text)
                _state.update { it.copy(sent = true, hero = it.hero?.copy(tomorrow = text)) }
            } catch (e: Exception) {
                _state.update { it.copy(unsent = text) }
                onError(e)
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
    val lead = hero.context.ifEmpty { null } ?: BriefLogic.active(hero, now).firstOrNull()?.text ?: hero.leads.firstOrNull()?.text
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

/** Icon of a section (server names: alert, weather, calendar, check, box, mail, heart, coins, star, sun). */
private fun sectionIcon(name: String): ImageVector = when (name) {
    "alert" -> Icons.Default.Warning
    "weather" -> Icons.Default.Info
    "calendar" -> Icons.Default.DateRange
    "check" -> Icons.Default.Check
    "box" -> Icons.Default.ShoppingCart
    "mail" -> Icons.Default.Email
    "heart" -> Icons.Default.Favorite
    "coins" -> Icons.Default.AddCircle
    "sun" -> Icons.Default.Home
    else -> Icons.Default.Star
}

/** "Read it to me": speaks [text] with the phone's own text-to-speech; only when asked, never on its own. */
@Composable
private fun rememberSpeaker(): (String) -> Unit {
    val ctx = LocalContext.current
    var tts by remember { mutableStateOf<TextToSpeech?>(null) }
    DisposableEffect(Unit) {
        var engine: TextToSpeech? = null
        engine = TextToSpeech(ctx.applicationContext) { status ->
            if (status == TextToSpeech.SUCCESS) tts = engine
        }
        onDispose { engine?.stop(); engine?.shutdown(); tts = null }
    }
    return { text -> tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "brief") }
}

/**
 * The full brief (bottom sheet body): the context line, one calm section per entry in server order (todos with tick
 * boxes), "Read it to me", "for tomorrow". An older server's lead lines and collapsible sections still render.
 */
@Composable
fun BriefSheetBody(brief: BriefController, onTick: (Int) -> Unit = {}, onOpenTodos: () -> Unit = {}) {
    val ui by brief.state.collectAsStateWithLifecycle()
    val hero = ui.hero ?: return
    val now = rememberMinute()
    val speak = rememberSpeaker()
    val secs = BriefLogic.visible(hero)
    val sectioned = hero.context.isNotEmpty() || secs.any { it.icon.isNotEmpty() }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.animateContentSize(tween(motionMs(200)))) {
        MonoLabel(editionLabel(hero.edition), color = Jarvis.Accent)
        if (AsOfLogic.visible(ui.stale)) MonoLabel(stringResource(R.string.asof_offline, AsOfLogic.hm(ui.asOf)))
        if (sectioned) {
            if (hero.context.isNotEmpty()) Text(hero.context, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            secs.forEach { s -> BriefCardSection(s, onTick = { brief.tickTodo(it); onTick(it) }, onOpenTodos = onOpenTodos) }
        } else {
            val leads = BriefLogic.active(hero, now)
            leads.firstOrNull()?.let { Text(it.text, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text) }
            leads.drop(1).forEach { Text(it.text, style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted) }
            secs.forEach { s ->
                BriefSectionView(s, hero.prefs[s.key], onMode = { brief.setMode(s.key, it) }, onOpened = { brief.opened(s.key) })
            }
            if (hero.closing.isNotEmpty()) Text(hero.closing, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        if (BriefLogic.canSpeak(ui.spoken)) Pill(stringResource(R.string.brief_read), onClick = { speak(ui.spoken) })
        ForTomorrow(hero.tomorrow, ui.sent, ui.unsent) { brief.tomorrow(it) }
    }
}

/** One section of the sectioned card: icon + title, 1-3 lines; the todos section shows tick boxes and opens the todos on tap. */
@Composable
private fun BriefCardSection(s: BriefSection, onTick: (Int) -> Unit, onOpenTodos: () -> Unit) {
    val isTodos = s.key == "todos"
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().then(if (isTodos) Modifier.clickable(onClick = onOpenTodos) else Modifier).padding(vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(sectionIcon(s.icon), null, Modifier.size(16.dp), tint = Jarvis.Accent)
            Text(s.heading, style = MaterialTheme.typography.titleSmall, color = Jarvis.Accent)
        }
        s.items.forEach { t ->
            Row(Modifier.fillMaxWidth().padding(start = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = false, onCheckedChange = { onTick(t.id) })
                Text(
                    t.text, Modifier.weight(1f).clickable(onClick = onOpenTodos), style = MaterialTheme.typography.bodyMedium,
                    color = if (t.overdue) Jarvis.Accent else Jarvis.Text,
                )
                t.due?.let { MonoLabel(it) }
            }
        }
        if (s.items.isEmpty()) {
            s.lines.forEach { Text(it, Modifier.padding(start = 24.dp, bottom = 2.dp), style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text) }
        }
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
fun ForTomorrow(current: String?, sent: Boolean, unsent: String?, onSend: (String) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    LaunchedEffect(unsent) { if (unsent != null && text.isBlank()) text = unsent }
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

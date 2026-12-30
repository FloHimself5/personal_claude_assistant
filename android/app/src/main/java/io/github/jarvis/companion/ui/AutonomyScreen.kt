package io.github.jarvis.companion.ui

import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.AutonomyLogic
import io.github.jarvis.companion.data.DidDay
import io.github.jarvis.companion.data.DidItem
import io.github.jarvis.companion.data.DidMeta
import io.github.jarvis.companion.data.LevelKind
import io.github.jarvis.companion.data.shownState
import kotlinx.coroutines.delay
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.kit.Switch

/** "Jarvis did": what Jarvis did on its own (undo, Do it / Skip), the on-off switch, and the Levels sub-page. */
@Composable
fun AutonomyScreen(c: AutonomyController, modifier: Modifier = Modifier) {
    val ui by c.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    var levelsOpen by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(Unit) { c.refresh() }
    PageBackHandler(enabled = levelsOpen) { levelsOpen = false } // Back on Levels returns to the feed first
    LaunchedEffect(levelsOpen) { if (levelsOpen) c.refreshLevels() }
    LaunchedEffect(ui.error) {
        // with data on screen the failure is a toast; without it the page says "offline" calmly
        if (ui.error != null && ui.feed != null) { Toast.makeText(ctx, ui.error, Toast.LENGTH_LONG).show(); c.errorShown() }
    }
    val scroll = rememberLazyListState() // up here: the feed is found where it was left
    if (levelsOpen) LevelsPage(c, ui, { levelsOpen = false }, modifier) else FeedPage(c, ui, scroll, { levelsOpen = true }, modifier)
}

@Composable
private fun rememberNowSec(): Long {
    var now by remember { mutableLongStateOf(System.currentTimeMillis() / 1000) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(15_000)
            now = System.currentTimeMillis() / 1000
        }
    }
    return now
}

@Composable
private fun FeedPage(c: AutonomyController, ui: AutonomyUi, scroll: LazyListState, openLevels: () -> Unit, modifier: Modifier) {
    val zone = remember { ZoneId.systemDefault() }
    val now = rememberNowSec()
    val feed = ui.feed
    var kind by rememberSaveable { mutableStateOf<String?>(null) }
    val kinds = remember(feed) { feed?.items?.map { it.kind to it.kindTitle }?.distinct().orEmpty() }
    val shownKind = kind?.takeIf { k -> kinds.any { it.first == k } }
    val days = remember(feed, shownKind) { feed?.let { f -> AutonomyLogic.groupByDay(f.items.filter { shownKind == null || it.kind == shownKind }, zone) }.orEmpty() }
    PullToRefreshBox(isRefreshing = ui.loading, onRefresh = c::refresh, modifier = modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), scroll, contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            item {
                HeaderCard(feed?.meta, ui.busy.contains(AutonomyController.SWITCH), now, zone, c::setPaused, openLevels)
            }
            if (kinds.size > 1) item {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    items(kinds, key = { it.first }) { (k, title) -> Chip(title, shownKind == k) { kind = if (shownKind == k) null else k } }
                }
            }
            if (feed == null) {
                item {
                    Text(
                        stringResource(if (ui.error != null) R.string.did_offline else R.string.did_loading),
                        color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium,
                    )
                }
            } else if (days.isEmpty()) {
                item { Text(stringResource(R.string.did_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium) }
            }
            days.forEach { day ->
                item(key = "h" + day.date) { MonoLabel(dayLabel(day), Modifier.padding(top = 6.dp)) }
                items(day.items, key = { it.id }) { ActionCard(it, now, zone, it.id in ui.busy, c) }
            }
        }
    }
}

@Composable
private fun HeaderCard(meta: DidMeta?, busy: Boolean, now: Long, zone: ZoneId, onPaused: (Boolean) -> Unit, openLevels: () -> Unit) {
    GlassCard(Modifier.fillMaxWidth()) {
        if (meta != null) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(
                        stringResource(if (meta.on) R.string.did_switch_on else R.string.did_switch_paused),
                        style = MaterialTheme.typography.titleMedium, color = Jarvis.Text,
                    )
                    Text(
                        stringResource(if (meta.on) R.string.did_switch_hint_on else R.string.did_switch_hint_paused),
                        color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
                    )
                }
                Switch(checked = meta.on, onCheckedChange = { onPaused(!it) }, enabled = !busy && meta.enabled)
            }
            usageLine(meta, zone)?.let { Text(it, Modifier.padding(top = 8.dp), color = if (meta.deferring) Jarvis.Warn else Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
        } else {
            Text(stringResource(R.string.did_intro), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        }
        Row(Modifier.padding(top = 10.dp)) { Pill(stringResource(R.string.did_levels_btn), onClick = openLevels) }
    }
}

@Composable
private fun usageLine(m: DidMeta, zone: ZoneId): String? {
    val pct = m.usagePercent?.toInt() ?: return null
    if (!m.deferring) return stringResource(R.string.did_usage_ok, pct)
    val until = m.resetsAt?.let { AutonomyLogic.clock(it, zone).toString() }
    return if (until != null) stringResource(R.string.did_usage_deferring_until, pct, until) else stringResource(R.string.did_usage_deferring, pct)
}

@Composable
private fun dayLabel(d: DidDay): String {
    val today = LocalDate.now()
    return when (d.date) {
        today -> stringResource(R.string.md_today)
        today.minusDays(1) -> stringResource(R.string.did_yesterday)
        else -> d.date.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM))
    }
}

@Composable
private fun ActionCard(item: DidItem, now: Long, zone: ZoneId, busy: Boolean, c: AutonomyController) {
    val shown = item.shownState()
    var open by rememberSaveable(item.id) { mutableStateOf(false) }
    GlassCard(Modifier.fillMaxWidth(), onClick = { open = !open }, tone = if (shown == "pending") Jarvis.Accent else Color.Unspecified) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            MonoLabel(AutonomyLogic.clock(item.created, zone).toString())
            MonoLabel(levelText(item.level), color = Jarvis.Accent)
            MonoLabel(stateText(shown), color = if (shown == "failed") Jarvis.Error else Jarvis.TextMuted)
        }
        Text(item.title, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text, maxLines = if (open) Int.MAX_VALUE else 3, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
        Text(item.kindTitle, color = Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall)
        if (item.answeredByYou && item.answer.isNotBlank()) Text(stringResource(R.string.did_answered_with, item.answer), Modifier.padding(top = 2.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        if (open) Text(
            java.time.Instant.ofEpochSecond(item.created).atZone(zone).toLocalDateTime().toString().replace("T", " ").take(16) + " · " + item.kind,
            Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
        )
        val left = AutonomyLogic.undoLeft(item, now)
        if (left != null) {
            val until = AutonomyLogic.undoUntil(item, zone).toString()
            Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Pill(stringResource(R.string.did_undo), enabled = !busy) { c.act("undo", item.id) }
                Text(stringResource(R.string.did_undo_until, until), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
        } else if (shown == "pending") {
            Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Pill(stringResource(R.string.did_do_it), strong = true, enabled = !busy) { c.act("approve", item.id) }
                Pill(stringResource(R.string.did_skip), enabled = !busy) { c.act("deny", item.id) }
            }
        }
    }
}

@Composable
private fun levelText(level: String): String = stringResource(
    when (level) {
        "silent" -> R.string.did_level_silent
        "tell" -> R.string.did_level_tell
        "ask" -> R.string.did_level_ask
        else -> R.string.did_level_off
    },
)

@Composable
private fun stateText(state: String): String = stringResource(
    when (state) {
        "done" -> R.string.did_state_done
        "undone" -> R.string.did_state_undone
        "pending" -> R.string.did_state_pending
        "denied" -> R.string.did_state_denied
        "answered" -> R.string.did_state_answered
        "expired" -> R.string.did_state_expired
        else -> R.string.did_state_failed
    },
)

/** The Levels sub-page: every automation kind with its level, changeable up to its cap. */
@Composable
private fun LevelsPage(c: AutonomyController, ui: AutonomyUi, back: () -> Unit, modifier: Modifier) {
    val data = ui.levels
    LazyColumn(modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Pill(stringResource(R.string.did_back), onClick = back)
                MonoLabel(stringResource(R.string.did_levels_title))
            }
            Text(stringResource(R.string.did_levels_intro), Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        }
        if (data == null) {
            item {
                Text(
                    stringResource(if (ui.error != null) R.string.did_offline else R.string.did_loading),
                    color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
        data?.let { d ->
            items(d.kinds, key = { it.name }) { k -> KindCard(k, d.allowed, k.name in ui.busy) { c.setLevel(k.name, it) } }
        }
    }
}

@Composable
private fun KindCard(k: LevelKind, allowed: List<String>, busy: Boolean, set: (String) -> Unit) {
    GlassCard(Modifier.fillMaxWidth()) {
        Text(k.label, style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
        if (k.locked) {
            Text(stringResource(R.string.did_locked), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            return@GlassCard
        }
        Text(stringResource(R.string.did_cap, levelText(k.cap)), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        if (k.lowered) Text(stringResource(R.string.did_lowered), color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall)
        if (k.suggestRaise) Text(stringResource(R.string.did_suggest), color = Jarvis.Accent, style = MaterialTheme.typography.bodySmall)
        androidx.compose.foundation.layout.FlowRow(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            AutonomyLogic.choices(k, allowed).forEach { l ->
                Pill(levelText(l), selected = l == k.level, enabled = !busy && l != k.level) { set(l) }
            }
        }
    }
}

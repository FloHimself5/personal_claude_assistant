package io.github.jarvis.companion.ui

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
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
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.LaunchedEffect
import io.github.jarvis.companion.data.BriefLogic
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.DayCards
import io.github.jarvis.companion.data.LiveLeave
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.WeekItem
import java.time.LocalDate

/** Cards the user switched off on My day (only [io.github.jarvis.companion.data.CardKind.hideable] ones); kept on the phone. */
class DayCardStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("my_day", Context.MODE_PRIVATE)
    var hidden: Set<String> by mutableStateOf(decode(runCatching { prefs.getString(KEY, null) }.getOrNull()))
        private set

    fun toggle(key: String) {
        hidden = if (key in hidden) hidden - key else hidden + key
        runCatching { prefs.edit().putString(KEY, encode(hidden)).apply() }
    }

    companion object {
        private const val KEY = "hidden_cards"
        fun encode(keys: Set<String>) = keys.sorted().joinToString(",")
        fun decode(raw: String?): Set<String> = raw.orEmpty().split(',').map { it.trim() }.filter { it.isNotEmpty() }.toSet()
    }
}

/** The shared look of My day's sheets: a mono title, scrollable content. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DaySheetFrame(title: String, onDismiss: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = Jarvis.Panel) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 16.dp).navigationBarsPadding(),
        ) {
            MonoLabel(title, Modifier.padding(bottom = 8.dp), color = Jarvis.Accent)
            content()
        }
    }
}

/** The full agenda (the former timeline), with each row's action. */
@Composable
fun AgendaSheet(items: List<TodayItem>, onAction: (TodayItem) -> Unit, onInterests: (() -> Unit)? = null, onDismiss: () -> Unit) {
    DaySheetFrame(stringResource(R.string.md_agenda_title), onDismiss) {
        if (items.isEmpty()) Text(stringResource(R.string.today_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
        items.forEachIndexed { i, item -> TimelineRow(item, last = i == items.lastIndex, onInterests = onInterests) { onAction(item) } }
    }
}

/** The next seven days, by day. */
@Composable
fun WeekSheet(week: List<WeekItem>, today: LocalDate, onDismiss: () -> Unit) {
    DaySheetFrame(stringResource(R.string.md_week_title), onDismiss) {
        val days = DayCards.weekDays(week)
        if (days.isEmpty()) Text(stringResource(R.string.md_week_quiet), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
        days.forEach { (date, rows) ->
            MonoLabel(dayLabel(date, today), Modifier.padding(top = 10.dp, bottom = 2.dp))
            rows.forEach { w ->
                Row(Modifier.padding(vertical = 3.dp), verticalAlignment = Alignment.Top) {
                    Text(w.time ?: "–", Modifier.width(52.dp), style = Jarvis.Label, color = Jarvis.TextMuted)
                    Column(Modifier.weight(1f)) {
                        Text(w.title, style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        if (w.detail.isNotBlank()) Text(w.detail, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
    }
}

/** The evening wrap-up: what is still open, a note for tomorrow, and "plan tomorrow with Jarvis". */
@Composable
fun ShutdownSheet(items: List<TodayItem>, brief: BriefController?, onPlan: () -> Unit, onDismiss: () -> Unit) {
    DaySheetFrame(stringResource(R.string.md_shutdown_title), onDismiss) {
        val open = items.filter { !it.done && it.kind == "todo" }
        val done = items.count { it.done && it.kind != "leave" }
        if (done > 0) Text("$done " + stringResource(R.string.md_done_line), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
        if (open.isNotEmpty()) {
            MonoLabel(stringResource(R.string.md_shutdown_open_label), Modifier.padding(top = 10.dp))
            open.forEach { SheetRow("· " + it.title) }
        }
        if (brief != null) {
            val ui by brief.state.collectAsStateWithLifecycle()
            ForTomorrow(ui.hero?.tomorrow, ui.sent, ui.unsent) { brief.tomorrow(it) }
        }
        Pill(stringResource(R.string.md_shutdown_plan), Modifier.padding(top = 12.dp), strong = true, onClick = onPlan)
    }
}

/** The full brief, opened from the brief line or the weather card. */
@Composable
fun BriefSheet(brief: BriefController, onTick: (Int) -> Unit, onOpenTodos: () -> Unit, onDismiss: () -> Unit) {
    DaySheetFrame(stringResource(R.string.md_brief_title), onDismiss) { BriefSheetBody(brief, onTick, onOpenTodos) }
}

/** The live leave-by with route, navigate and skip. */
@Composable
fun LeaveSheet(live: LiveLeave, onRoute: () -> Unit, onDismiss: () -> Unit) {
    DaySheetFrame(stringResource(R.string.md_card_leave), onDismiss) {
        LiveLeaveCard(live, onRoute = { onDismiss(); onRoute() })
    }
}

/** "Customize": switch the optional cards on or off. */
@Composable
fun CustomizeCardsSheet(store: DayCardStore, brief: BriefController? = null, onDismiss: () -> Unit) {
    DaySheetFrame(stringResource(R.string.md_customize), onDismiss) {
        Text(stringResource(R.string.md_customize_hint), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, modifier = Modifier.padding(bottom = 8.dp))
        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            DayCards.HIDEABLE.forEach { k ->
                Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(k.label), Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge, color = Jarvis.Text)
                    Switch(
                        checked = k.key !in store.hidden,
                        onCheckedChange = { store.toggle(k.key) },
                        colors = SwitchDefaults.colors(checkedTrackColor = Jarvis.Accent, checkedThumbColor = Jarvis.OnAccent),
                    )
                }
            }
        }
        if (brief != null) BriefSwitchesList(brief)
    }
}

/** "Briefing sections": one switch per section of the morning brief (saved on the server, undone if it fails). */
@Composable
fun BriefSwitchesList(brief: BriefController) {
    val ui by brief.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { brief.loadSwitches() }
    if (ui.switches.keys.isEmpty()) return
    MonoLabel(stringResource(R.string.brief_sections), Modifier.padding(top = 14.dp, bottom = 4.dp))
    ui.switches.keys.forEach { k ->
        Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(briefSectionLabel(k)), Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge, color = Jarvis.Text)
            Switch(
                checked = BriefLogic.isOn(ui.switches, k),
                onCheckedChange = { brief.setSwitch(k, it) },
                colors = SwitchDefaults.colors(checkedTrackColor = Jarvis.Accent, checkedThumbColor = Jarvis.OnAccent),
            )
        }
    }
}

private fun briefSectionLabel(key: String): Int = when (key) {
    "alerts" -> R.string.brief_sec_alerts
    "weather" -> R.string.brief_sec_weather
    "appointments" -> R.string.brief_sec_appointments
    "todos" -> R.string.brief_sec_todos
    "parcels" -> R.string.brief_sec_parcels
    "eatsoon" -> R.string.brief_sec_eatsoon
    "mail" -> R.string.brief_sec_mail
    "health" -> R.string.brief_sec_health
    "money" -> R.string.brief_sec_money
    "foryou" -> R.string.brief_sec_foryou
    "app" -> R.string.brief_sec_app
    else -> R.string.brief_sec_chat
}

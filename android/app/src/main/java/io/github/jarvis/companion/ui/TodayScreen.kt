package io.github.jarvis.companion.ui

import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.layout.Spacer
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import io.github.jarvis.companion.data.LiveJob
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.TodayActionKind
import io.github.jarvis.companion.data.TodayData
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.widget.NextUp
import io.github.jarvis.companion.widget.WidgetFormat
import io.github.jarvis.companion.widget.parseWidgets
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

data class TodayUi(
    val data: TodayData? = null,
    val loading: Boolean = false,
    val error: String? = null,
    /** The next appointment (today or tomorrow) for the empty state. */
    val nextUp: NextUp? = null,
)

/** Today tab state: loads `/today` (server-cached 60 s). */
class TodayController(private val scope: CoroutineScope, private val api: () -> Api?) {
    private val _state = MutableStateFlow(TodayUi())
    val state: StateFlow<TodayUi> = _state

    fun refresh(force: Boolean = true) {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val d = a.today(refresh = force)
                // nothing on today: look up the next appointment for the empty state
                val next = if (d.items.isEmpty()) runCatching { parseWidgets(a.widgets()).nextUp }.getOrNull() else null
                _state.update { TodayUi(data = d, nextUp = next) }
            } catch (e: Exception) {
                val msg = if (e is ApiException && e.code == 404) "This server has no Today timeline yet (update Jarvis)." else e.message ?: "$e"
                _state.update { it.copy(loading = false, error = msg) }
            }
        }
    }

    /** After an action command was sent, give the server a moment, then reload. */
    fun refreshSoon() {
        scope.launch {
            delay(2_500)
            refresh(force = true)
        }
    }

    fun clear() = _state.update { TodayUi() }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TodayScreen(
    today: TodayController,
    onChat: (String) -> Unit,
    onSend: (String) -> Unit,
    modifier: Modifier = Modifier,
    jobs: List<LiveJob> = emptyList(),
    onCancelJob: (String) -> Unit = {},
    learn: LearnController? = null,
    onOpenLearn: () -> Unit = {},
    brief: BriefController? = null,
    update: io.github.jarvis.companion.update.UpdateController? = null,
    onRoute: () -> Unit = {},
    /** The shortcuts block (quick chips, pinned tools, All tools), moved here from the Jarvis tab. */
    shortcuts: (@Composable () -> Unit)? = null,
) {
    val ui by today.state.collectAsStateWithLifecycle()
    var sheetId by rememberSaveable { mutableStateOf<String?>(null) }
    val running = jobs.filter { it.active }
    val now = rememberTicker(running.isNotEmpty())
    val ctx = LocalContext.current
    LaunchedEffect(Unit) { today.refresh(force = false) }
    LaunchedEffect(learn) { learn?.refresh() }
    val live = rememberLiveLeave()
    val learnToday = learn?.state?.collectAsStateWithLifecycle()?.value?.today
    sheetId?.let { id ->
        val job = jobs.firstOrNull { it.id == id }
        if (job == null) sheetId = null else JobSheet(job, onCancel = { onCancelJob(id) }, onDismiss = { sheetId = null })
    }
    PullToRefreshBox(isRefreshing = ui.loading, onRefresh = { today.refresh(force = true); brief?.refresh(live = true) }, modifier = modifier.fillMaxSize()) {
        val listState = androidx.compose.foundation.lazy.rememberLazyListState()
        ScrollToTopOnRetap(listState)
        LazyColumn(Modifier.fillMaxSize(), listState, contentPadding = PaddingValues(bottom = 24.dp)) {
            item {
                val date = runCatching { LocalDate.parse(ui.data?.date) }.getOrNull() ?: LocalDate.now()
                ScreenTitle(stringResource(R.string.jt_today_title), date.format(DateTimeFormatter.ofPattern("EEEE · d MMM", Locale.getDefault())))
            }
            if (shortcuts != null) item(key = "shortcuts") { shortcuts() }
            if (live != null) {
                item { LiveLeaveCard(live, onRoute, Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) }
            }
            if (update != null) {
                item { UpdateBanner(update, Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) }
            }
            if (brief != null) {
                item { BriefHeroCard(brief, Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) }
            }
            if (running.isNotEmpty()) {
                item { MonoLabel(stringResource(R.string.ui_now), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), color = Jarvis.Accent) }
                items(running, key = { "job:${it.id}" }) { job ->
                    AgentPill(job, now, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp)) { sheetId = job.id }
                }
                item { Spacer(Modifier.height(8.dp)) }
            }
            if (io.github.jarvis.companion.data.LearnLogic.showCard(learnToday)) {
                item { LearnTodayCard(learnToday!!, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), onOpenLearn) }
            }
            ui.error?.let { err ->
                item { Text(err, Modifier.padding(horizontal = 16.dp, vertical = 8.dp), color = MaterialTheme.colorScheme.error) }
            }
            val items = ui.data?.items
            if (items != null && items.isEmpty()) {
                item {
                    GlassCard(Modifier.fillMaxWidth().padding(16.dp)) {
                        Text(stringResource(R.string.today_empty), style = MaterialTheme.typography.titleMedium)
                        ui.nextUp?.let { n ->
                            Text(
                                stringResource(R.string.today_next, n.title, WidgetFormat.nextWhen(n)),
                                Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium,
                            )
                        }
                        Pill(stringResource(R.string.today_plan), Modifier.padding(top = 10.dp), strong = true) {
                            onSend(ctx.getString(R.string.today_plan_prompt))
                        }
                    }
                }
            } else if (items == null && ui.error == null) {
                item {
                    Column(Modifier.fillMaxWidth().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        BreathSpinner()
                        MonoLabel(stringResource(R.string.ui_loading))
                    }
                }
            }
            itemsIndexed(items.orEmpty(), key = { i, it -> "$i:${it.kind}:${it.title}" }) { i, item ->
                TimelineRow(item, last = i == items!!.lastIndex) {
                    val a = item.action ?: return@TimelineRow
                    when (a.kind) {
                        TodayActionKind.CHAT -> onChat(a.value)
                        TodayActionKind.ACTION -> { onSend(a.value); today.refreshSoon() }
                        TodayActionKind.URL -> LinkOpener.open(ctx, a.value)
                    }
                }
            }
        }
    }
}

@Composable
private fun TimelineRow(item: TodayItem, last: Boolean, onAction: () -> Unit) {
    val accent = when (item.kind) {
        "leave" -> Jarvis.Warn
        "decision", "job" -> Jarvis.Warn
        "todo" -> if (item.time == null) Jarvis.Error else Jarvis.Accent
        else -> Jarvis.Accent
    }
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp)
            .alpha(if (item.done) 0.5f else 1f)
            .animateContentSize(tween(motionMs(200))),
    ) {
        Text(
            item.clock,
            style = Jarvis.Label,
            color = Jarvis.TextMuted,
            modifier = Modifier.width(56.dp).padding(top = 14.dp),
            maxLines = 1,
        )
        // rail: a dot per row joined by a hairline
        Column(Modifier.width(18.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Box(Modifier.width(1.dp).height(16.dp).background(Jarvis.BorderSoft))
            GlowDot(Modifier.size(8.dp), color = if (item.done) Jarvis.TextMuted else accent)
            if (!last) Box(Modifier.width(1.dp).height(56.dp).background(Jarvis.BorderSoft))
        }
        Column(Modifier.weight(1f).padding(start = 8.dp, top = 10.dp, bottom = 10.dp)) {
            Text(item.title, style = MaterialTheme.typography.titleSmall, color = Jarvis.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (item.detail.isNotEmpty()) {
                Text(item.detail, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            item.action?.let { a ->
                Pill(a.label, Modifier.padding(top = 6.dp), onClick = onAction)
            }
        }
        if (item.done) Box(Modifier.padding(top = 16.dp).size(6.dp).background(Jarvis.TextMuted, CircleShape))
    }
}

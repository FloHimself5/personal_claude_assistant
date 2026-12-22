package io.github.jarvis.companion.ui

import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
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
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.AutonomyLogic
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.CardKind
import io.github.jarvis.companion.data.DayCard
import io.github.jarvis.companion.data.DayCards
import io.github.jarvis.companion.data.DayInput
import io.github.jarvis.companion.data.LearnLogic
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.MoneySummary
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.PresenceInfo
import io.github.jarvis.companion.data.TodayActionKind
import io.github.jarvis.companion.data.TodayData
import io.github.jarvis.companion.data.InterestsLogic
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.parseToday
import io.github.jarvis.companion.widget.NextUp
import io.github.jarvis.companion.widget.WidgetFormat
import io.github.jarvis.companion.widget.parseWidgets
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

data class TodayUi(
    val data: TodayData? = null,
    val loading: Boolean = false,
    val error: String? = null,
    /** The next appointment (today or tomorrow) for the empty state. */
    val nextUp: NextUp? = null,
    /** The shared-expenses balance for the Money card (null when off or not loaded). */
    val money: MoneySummary? = null,
    /** The partner's coarse presence for the Us card (null when the us feature is off). */
    val presence: PresenceInfo? = null,
    /** Set while [data] is the saved copy (offline): when it was saved (epoch ms). */
    val savedAt: Long? = null,
)

/** My day state: loads `/today` (server-cached 60 s), keeps the last copy for offline, and the money balance when on. */
class TodayController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val cache: OfflineCache? = null,
    private val moneyOn: () -> Boolean = { false },
    private val usOn: () -> Boolean = { false },
) {
    private val _state = MutableStateFlow(TodayUi())
    val state: StateFlow<TodayUi> = _state

    fun refresh(force: Boolean = true) {
        val a = api() ?: return showSaved(null)
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val raw = a.rawToday(refresh = force)
                val d = parseToday(JSONObject(raw))
                cache?.put(CACHE_KEY, raw)
                // nothing on today: look up the next appointment for the empty state
                val next = if (d.items.isEmpty()) runCatching { parseWidgets(a.widgets()).nextUp }.getOrNull() else null
                val money = if (moneyOn()) runCatching { a.moneySummary() }.getOrNull() else null
                val presence = if (usOn()) runCatching { a.usPresence() }.getOrNull() else null
                _state.update { TodayUi(data = d, nextUp = next, money = money ?: it.money, presence = presence ?: it.presence) }
            } catch (e: Exception) {
                val msg = if (e is ApiException && e.code == 404) "This server has no Today timeline yet (update Jarvis)." else e.message ?: "$e"
                showSaved(msg)
            }
        }
    }

    /** Offline or failing: keep what is shown, else fall back to the saved copy (marked with its time). */
    private fun showSaved(error: String?) {
        val saved = if (_state.value.data == null) cache?.get(CACHE_KEY) else null
        val parsed = saved?.let { runCatching { parseToday(JSONObject(it)) }.getOrNull() }
        _state.update {
            it.copy(
                loading = false,
                error = error ?: it.error,
                data = it.data ?: parsed,
                savedAt = if (it.data == null && parsed != null) cache?.savedAt(CACHE_KEY) else it.savedAt,
            )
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

    companion object {
        const val CACHE_KEY = "today"
    }
}

/** Which bottom sheet of My day is open. */
private enum class DaySheet { AGENDA, WEEK, SHUTDOWN, BRIEF, LEAVE, CUSTOMIZE }

/**
 * The "My day" tab: up to seven small cards that reorder by the time of day ([DayCards]), a compact brief line (the full
 * brief opens in a sheet) and the week ahead. Card taps open the owning tab or page; the agenda and the week open as
 * sheets. Shortcuts live on the Jarvis tab.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TodayScreen(
    today: TodayController,
    onChat: (String) -> Unit,
    /** Sends a row action's command in the background (the agenda's Done / Run now). */
    onSend: (String) -> Unit,
    modifier: Modifier = Modifier,
    /** Sends a message and shows the chat (cards and prompts whose answer is worth reading). */
    onAsk: (String) -> Unit = onSend,
    jobs: List<LiveJob> = emptyList(),
    learn: LearnController? = null,
    /** "Jarvis did" feed; the card shows when something ran in the last 24 h. */
    did: AutonomyController? = null,
    brief: BriefController? = null,
    /** Mail triage; the "needs a reply" row shows when it holds mails to answer. Null when the mail feature is off. */
    post: PostController? = null,
    /** Sleep + steps for the Health card; null when the health feature is off. */
    health: HealthSummaryController? = null,
    /** Opens a tab or page by its goTo name (`jarvis`, `money`, `learn`, `us`, `paperwork`, `mealplan`). */
    onOpen: (String) -> Unit = {},
    onTodos: () -> Unit = { onAsk("/todos") },
    /** Ticks a focus todo off (the todos controller); the card drops it at once. */
    onTickTodo: (Int) -> Unit = {},
    onRoute: () -> Unit = {},
) {
    val ui by today.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val store = remember(ctx) { DayCardStore(ctx) }
    var sheet by rememberSaveable { mutableStateOf<DaySheet?>(null) }
    var ticked by remember { mutableStateOf(setOf<Int>()) }
    LaunchedEffect(Unit) { today.refresh(force = false) }
    LaunchedEffect(learn) { learn?.refresh() }
    LaunchedEffect(health) { health?.refresh() }
    LaunchedEffect(post) { post?.refresh() }
    val replyCount = post?.state?.collectAsStateWithLifecycle()?.value?.counts?.get(io.github.jarvis.companion.data.MailLogic.REPLY) ?: 0
    val healthSummary = health?.state?.collectAsStateWithLifecycle()?.value?.summary
    val live = rememberLiveLeave()
    val learnToday = learn?.state?.collectAsStateWithLifecycle()?.value?.today
    val now = rememberNow()
    val data = ui.data
    val strings = remember(ctx) { ctx.appStrings() }
    val didFeed = did?.state?.collectAsStateWithLifecycle()?.value?.feed
    val didNow = System.currentTimeMillis() / 1000
    val didCount = didFeed?.let { AutonomyLogic.recentCount(it.items, didNow) } ?: 0
    val didPending = didFeed?.let { AutonomyLogic.pending(it.items, didNow) } ?: 0
    LaunchedEffect(did != null) { did?.refresh() }
    val cards = remember(data, live, jobs, learnToday, ui.money, healthSummary, ui.presence, now, store.hidden, didCount, didPending) {
        if (data == null) emptyList()
        else DayCards.cards(
            DayInput(
                now = now,
                items = data.items,
                week = data.week,
                weather = data.weather,
                focus = data.focus.filter { it.id !in ticked },
                moreTodos = data.moreTodos,
                slipped = data.slipped,
                liveLeaveAt = live?.let { Instant.ofEpochMilli(it.departAt).atZone(ZoneId.systemDefault()).toLocalTime() },
                liveLeaveTitle = live?.title,
                jobsRunning = jobs.count { it.active && !it.needsYou },
                jobsWaiting = jobs.count { it.needsYou },
                learnDue = learnToday?.due ?: 0,
                learnStreakAtRisk = learnToday?.takeIf { LearnLogic.streakAtRisk(it) }?.streak?.current,
                money = ui.money,
                health = healthSummary,
                presence = ui.presence,
                didCount = didCount,
                didPending = didPending,
            ),
            store.hidden, strings,
        )
    }
    val runAction: (TodayItem) -> Unit = { item ->
        item.action?.let { a ->
            when (a.kind) {
                TodayActionKind.CHAT -> onChat(a.value)
                TodayActionKind.ACTION -> { onSend(a.value); today.refreshSoon() }
                TodayActionKind.URL -> LinkOpener.open(ctx, a.value)
            }
        }
    }
    val tap: (DayCard) -> Unit = { c ->
        when (c.kind) {
            CardKind.WEATHER -> sheet = if (brief != null) DaySheet.BRIEF else null
            CardKind.LEAVE -> if (live != null) sheet = DaySheet.LEAVE else {
                data?.items?.firstOrNull { it.kind == "leave" && !it.done && it.action != null }?.let(runAction) ?: run { sheet = DaySheet.AGENDA }
            }
            CardKind.AGENDA, CardKind.TONIGHT, CardKind.DONE, CardKind.ROUTINES -> sheet = DaySheet.AGENDA
            CardKind.TOMORROW -> sheet = DaySheet.WEEK
            CardKind.SHUTDOWN -> sheet = DaySheet.SHUTDOWN
            CardKind.TODOS -> onTodos()
            CardKind.JARVIS -> onOpen(c.link ?: "jarvis")
            CardKind.DINNER -> onOpen("mealplan")
            CardKind.LEARN -> onOpen("learn")
            CardKind.US -> onOpen("us")
            CardKind.MONEY -> onOpen("money")
            CardKind.HEALTH -> onOpen("health")
            CardKind.PAPERWORK -> onOpen("paperwork")
            CardKind.DID -> onOpen("did")
            CardKind.BIRTHDAYS -> onAsk("/birthdays")
        }
    }

    when (sheet) {
        DaySheet.AGENDA -> AgendaSheet(data?.items.orEmpty(), runAction, onInterests = { sheet = null; onOpen("interests") }) { sheet = null }
        DaySheet.WEEK -> WeekSheet(data?.week.orEmpty(), now.toLocalDate()) { sheet = null }
        DaySheet.SHUTDOWN -> ShutdownSheet(data?.items.orEmpty(), brief, onPlan = { sheet = null; onAsk(ctx.getString(R.string.md_shutdown_plan_prompt)) }) { sheet = null }
        DaySheet.BRIEF -> if (brief != null) BriefSheet(brief, onTick = { onTickTodo(it); today.refreshSoon() }, onOpenTodos = { sheet = null; onTodos() }) { sheet = null } else sheet = null
        DaySheet.LEAVE -> if (live != null) LeaveSheet(live, onRoute) { sheet = null } else sheet = null
        DaySheet.CUSTOMIZE -> CustomizeCardsSheet(store, brief) { sheet = null }
        null -> {}
    }

    PullToRefreshBox(isRefreshing = ui.loading, onRefresh = { today.refresh(force = true); brief?.refresh(live = true) }, modifier = modifier.fillMaxSize()) {
        val listState = rememberLazyListState()
        ScrollToTopOnRetap(listState)
        LazyColumn(Modifier.fillMaxSize(), listState, contentPadding = PaddingValues(bottom = 24.dp)) {
            item(key = "title") {
                val date = runCatching { LocalDate.parse(data?.date) }.getOrNull() ?: LocalDate.now()
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    ScreenTitle(
                        stringResource(R.string.jt_today_title),
                        date.format(DateTimeFormatter.ofPattern("EEEE · d MMM", Locale.getDefault())),
                        Modifier.weight(1f),
                    )
                    StatusChip(ui)
                    IconButton(onClick = { sheet = DaySheet.CUSTOMIZE }) {
                        Icon(Icons.Default.MoreVert, stringResource(R.string.md_customize), tint = Jarvis.TextMuted)
                    }
                }
            }
            if (brief != null) item(key = "brief") {
                BriefLine(brief, onOpen = { sheet = DaySheet.BRIEF }, Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
            }
            when {
                data == null && ui.error == null -> item(key = "loading") {
                    Column(Modifier.fillMaxWidth().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        BreathSpinner()
                        MonoLabel(stringResource(R.string.ui_loading))
                    }
                }
                data == null -> item(key = "error") {
                    GlassCard(Modifier.fillMaxWidth().padding(16.dp)) {
                        MonoLabel(stringResource(R.string.md_refresh_failed))
                        Text(ui.error.orEmpty(), Modifier.padding(top = 4.dp), style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)
                    }
                }
                cards.isEmpty() -> item(key = "quiet") {
                    GlassCard(Modifier.fillMaxWidth().padding(16.dp)) {
                        Text(stringResource(R.string.md_quiet), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                        ui.nextUp?.let { n ->
                            Text(
                                stringResource(R.string.today_next, n.title, WidgetFormat.nextWhen(n, io.github.jarvis.companion.data.Strings { id, a -> ctx.getString(id, *a) })),
                                Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium,
                            )
                        }
                        Pill(stringResource(R.string.today_plan), Modifier.padding(top = 10.dp), strong = true) {
                            onAsk(ctx.getString(R.string.today_plan_prompt))
                        }
                    }
                }
                else -> items(DayCards.rows(cards), key = { row -> row.joinToString { it.kind.key } }) { row ->
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 5.dp).animateContentSize(tween(motionMs(200))),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        row.forEach { c ->
                            SmartCard(c, Modifier.weight(1f), onClick = { tap(c) }, onTick = { id -> ticked = ticked + id; onTickTodo(id); today.refreshSoon() }, onLongClick = if (c.kind.hideable) ({ sheet = DaySheet.CUSTOMIZE }) else null)
                        }
                    }
                }
            }
            if (post != null && replyCount > 0) item(key = "reply-now") {
                GlassCard(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 5.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            androidx.compose.ui.res.pluralStringResource(R.plurals.today_mail_reply, replyCount, replyCount),
                            Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text,
                        )
                        Pill(stringResource(R.string.today_reply_now), strong = true) { post.replyNow(); onOpen("post") }
                    }
                }
            }
            val week = data?.week
            if (!week.isNullOrEmpty()) item(key = "week") {
                WeekCard(week, now.toLocalDate(), Modifier.padding(horizontal = 16.dp, vertical = 6.dp)) { sheet = DaySheet.WEEK }
            }
        }
    }
}

/** The clock for the cards: re-read every 30 s, so the mode and "nothing to say" follow the time. */
@Composable
private fun rememberNow(): LocalDateTime {
    var tick by remember { mutableLongStateOf(System.currentTimeMillis() / 30_000) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(30_000)
            tick = System.currentTimeMillis() / 30_000
        }
    }
    return remember(tick) { LocalDateTime.now().withSecond(0).withNano(0) }
}

/** Connection state as a small chip next to the title: only when offline (the saved copy) or refreshing failed. */
@Composable
private fun StatusChip(ui: TodayUi) {
    if (ui.data == null || (ui.error == null && ui.savedAt == null)) return
    val text = ui.savedAt?.let {
        stringResource(R.string.md_offline, DateTimeFormatter.ofPattern("HH:mm").format(Instant.ofEpochMilli(it).atZone(ZoneId.systemDefault())))
    } ?: stringResource(R.string.md_refresh_failed)
    Row(
        Modifier.clip(Jarvis.Pill).border(1.dp, Jarvis.BorderSoft, Jarvis.Pill).padding(horizontal = 10.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(6.dp).background(Jarvis.Warn, CircleShape))
        Text(text, Modifier.padding(start = 6.dp), style = Jarvis.Label, color = Jarvis.TextMuted, maxLines = 1)
    }
}

/** A small card: mono label, one big number or word, one line below. */
@Composable
private fun SmartCard(c: DayCard, modifier: Modifier, onClick: () -> Unit, onTick: (Int) -> Unit, onLongClick: (() -> Unit)?) {
    GlassCard(
        modifier.heightIn(min = 104.dp),
        border = if (c.alert) Jarvis.Warn.copy(alpha = 0.7f) else Jarvis.BorderSoft,
        onClick = onClick,
        onLongClick = onLongClick,
    ) {
        MonoLabel(stringResource(c.kind.label), color = if (c.alert) Jarvis.Warn else Jarvis.TextMuted)
        if (c.focus.isNotEmpty()) return@GlassCard FocusTodos(c, onTick)
        Text(
            c.value,
            Modifier.padding(top = 6.dp),
            style = MaterialTheme.typography.headlineSmall.copy(fontWeight = FontWeight.SemiBold, fontSize = 24.sp),
            color = if (c.alert) Jarvis.Warn else Jarvis.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Text(c.line, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        c.sub?.let { Text(it, style = Jarvis.Label, color = Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis) }
    }
}

/** The To-dos card: the focus top 3 with a tick each, and "and N more" (the card tap opens the sheet). */
@Composable
private fun FocusTodos(c: DayCard, onTick: (Int) -> Unit) {
    c.focus.forEach { t ->
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            androidx.compose.material3.Checkbox(checked = false, onCheckedChange = { onTick(t.id) })
            TodoPriorityDot(t.priority)
            Text(
                DayCards.clean(t.text), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium,
                color = if (t.overdue) Jarvis.Warn else Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
    }
    if (c.more > 0) Text(stringResource(R.string.md_todos_more, c.more), Modifier.padding(top = 2.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.Accent)
    c.sub?.let { Text(it, Modifier.padding(top = 2.dp), style = Jarvis.Label, color = Jarvis.TextMuted) }
}

/** "This week": the next few days' notable items, a tap opens the whole list. */
@Composable
private fun WeekCard(week: List<io.github.jarvis.companion.data.WeekItem>, today: LocalDate, modifier: Modifier, onClick: () -> Unit) {
    val shown = 4
    GlassCard(modifier.fillMaxWidth(), onClick = onClick) {
        MonoLabel(stringResource(R.string.md_card_week))
        Column(Modifier.padding(top = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            week.take(shown).forEach { w ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(dayLabel(w.date, today), Modifier.width(92.dp), style = Jarvis.Label, color = Jarvis.TextMuted, maxLines = 1)
                    Text(
                        listOfNotNull(w.time, DayCards.clean(w.title)).joinToString(" "),
                        style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            if (week.size > shown) Text(stringResource(R.string.md_week_more, week.size - shown), style = MaterialTheme.typography.bodySmall, color = Jarvis.Accent)
        }
    }
}

/** "Tomorrow" or a short weekday with the day ("Fri 18"). */
@Composable
internal fun dayLabel(iso: String, today: LocalDate): String {
    val d = runCatching { LocalDate.parse(iso) }.getOrNull() ?: return iso
    return if (d == today.plusDays(1)) stringResource(R.string.md_tomorrow)
    else d.format(DateTimeFormatter.ofPattern("EEE d", Locale.getDefault()))
}

/** One row of the agenda (the former timeline): time, a dot on the rail, title, detail and the row's action. */
@Composable
internal fun TimelineRow(item: TodayItem, last: Boolean, onInterests: (() -> Unit)? = null, onAction: () -> Unit) {
    // Spoiler guard (interests): a result stays hidden until the row is tapped
    var revealed by rememberSaveable(item.title) { mutableStateOf(false) }
    val hidden = InterestsLogic.hidden(item.spoiler, revealed)
    val accent = when (item.kind) {
        "leave", "decision", "job" -> Jarvis.Warn
        "todo" -> if (item.time == null) Jarvis.Error else Jarvis.Accent
        else -> Jarvis.Accent
    }
    Row(
        Modifier
            .fillMaxWidth()
            .alpha(if (item.done) 0.5f else 1f)
            .animateContentSize(tween(motionMs(200))),
    ) {
        Text(item.clock, style = Jarvis.Label, color = Jarvis.TextMuted, modifier = Modifier.width(56.dp).padding(top = 14.dp), maxLines = 1)
        Column(Modifier.width(18.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Box(Modifier.width(1.dp).height(16.dp).background(Jarvis.BorderSoft))
            GlowDot(Modifier.size(8.dp), color = if (item.done) Jarvis.TextMuted else accent)
            if (!last) Box(Modifier.width(1.dp).height(56.dp).background(Jarvis.BorderSoft))
        }
        Column(Modifier.weight(1f).padding(start = 8.dp, top = 10.dp, bottom = 10.dp)) {
            Text(
                if (hidden) stringResource(R.string.int_result_available) else InterestsLogic.shownTitle(item.title, item.fullTitle, item.spoiler, revealed),
                Modifier.then(if (hidden) Modifier.clickable { revealed = true } else Modifier),
                style = MaterialTheme.typography.titleSmall, color = Jarvis.Text, maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
            if (item.detail.isNotEmpty()) {
                Text(item.detail, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            item.action?.let { a -> Pill(a.label, Modifier.padding(top = 6.dp), onClick = onAction) }
            if (item.kind == "interest" && onInterests != null) Pill(stringResource(R.string.int_open), Modifier.padding(top = 6.dp), onClick = onInterests)
        }
        if (item.done) Box(Modifier.padding(top = 16.dp).size(6.dp).background(Jarvis.TextMuted, CircleShape))
    }
}

/** A tappable plain row (used in sheets). */
@Composable
internal fun SheetRow(text: String, modifier: Modifier = Modifier, onClick: (() -> Unit)? = null) {
    Text(
        text,
        modifier.fillMaxWidth().then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier).padding(vertical = 6.dp),
        style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text, maxLines = 2, overflow = TextOverflow.Ellipsis,
    )
}

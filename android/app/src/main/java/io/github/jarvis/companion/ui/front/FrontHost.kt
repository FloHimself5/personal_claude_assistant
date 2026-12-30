package io.github.jarvis.companion.ui.front

import androidx.compose.runtime.saveable.rememberSaveable
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.AnswerProblem
import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.ui.AppViewModel
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.NavStack
import io.github.jarvis.companion.ui.rememberVisits
import io.github.jarvis.companion.ui.RowBadge
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.UiState
import io.github.jarvis.companion.ui.appStrings
import io.github.jarvis.companion.ui.rememberLiveLeave
import java.time.Instant
import java.time.ZoneId
import kotlinx.coroutines.delay

/** How long an answer stays in his line on the front page. */
private const val ANSWER_SHOWN_S = 10 * 60

/** Sections that fill the height themselves and have their own controls at the bottom: no lift, they end above the orb. */
private val WEB_PAGES = setOf(MorePage.DASHBOARD)

/**
 * The new layout: the front page, the open section growing out of its tile, and Jarvis at the side of every section.
 * [nav] says where the user is; [section] draws a page without its title; [say] shows a short message (snackbar).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun FrontHost(
    vm: AppViewModel,
    state: UiState,
    talk: JarvisTalk,
    nav: NavStack,
    back: Float,
    avail: (String) -> Boolean,
    features: Map<String, Boolean>,
    padding: PaddingValues,
    title: @Composable (String) -> String,
    open: (String) -> Unit,
    openFresh: (String) -> Unit,
    openCard: (String) -> Unit,
    goBack: () -> Unit,
    close: () -> Unit,
    say: suspend (String) -> Unit,
    section: @Composable (String) -> Unit,
) {
    val ctx = LocalContext.current
    val strings = remember(ctx) { ctx.appStrings() }
    val board = remember { TileBoard() }
    val place = nav.here.place
    val inSection = place != Sections.FRONT
    var shown by remember { mutableStateOf(place) } // stays while the panel shrinks back
    var origin by remember { mutableStateOf(place) } // the tile the panel grew out of
    if (inSection && shown != place) shown = place
    if (inSection) (nav.places.getOrNull(nav.places.indexOfLast { it.place == Sections.FRONT } + 1)?.place ?: place).let { if (it != origin) origin = it }

    // ---- figures ----
    val inbox by vm.inbox.state.collectAsStateWithLifecycle()
    val facts by vm.front.state.collectAsStateWithLifecycle()
    val training by vm.training.state.collectAsStateWithLifecycle()
    val tiles = TileChoice.shown(FrontStore.tiles, avail)
    val now = rememberMinute()
    board.tiles = tiles
    board.spare = TileChoice.rest(tiles, avail)
    board.faces = remember(facts, now, training.active, inbox.count, tiles) {
        val input = TileInput(facts, now, training.active?.title, inbox.count)
        tiles.associateWith { FrontTiles.face(it, input, strings) }
    }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    // `/status` comes first; afterwards only what is out of date, one request at a time, while the page is visible
    val ready = state.status != null || state.statusError != null
    LaunchedEffect(inSection, ready, tiles, features, state.connected) {
        if (inSection || !ready) return@LaunchedEffect
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                vm.front.refresh(FrontParse.wanted(tiles, features))
                delay(60_000)
            }
        }
    }

    // the section just left may have changed its figure; once more when a change that waited (undo time, no signal) is sent
    val offline by vm.offline.state.collectAsStateWithLifecycle()
    LaunchedEffect(inSection, offline.pending.size) { if (!inSection) vm.front.refresh(FrontParse.sources(origin), force = true) }

    // ---- Jarvis ----
    val exchange = talk.asked?.let { TalkLogic.exchange(state.messages, it, state.sending > 0, state.connected) }
    val current = exchange?.takeIf { now.atZone(ZoneId.systemDefault()).toEpochSecond() - (talk.asked?.at ?: 0.0) < ANSWER_SHOWN_S }
    val live = rememberLiveLeave()
    val line = remember(facts, now, talk.questions.size, live, state.status?.person) {
        val leave = live?.let { Instant.ofEpochMilli(it.departAt).atZone(ZoneId.systemDefault()).toLocalDateTime() }?.takeIf { it.toLocalDate() == now.toLocalDate() }
        FrontLine.pick(
            LineInput(
                now, facts.facts, talk.questions.size, leave?.toLocalTime(), live?.title.orEmpty(),
                homeFresh = facts.states[FrontSource.HOME] == SourceState.OK, person = state.status?.person.orEmpty(),
            ),
            strings,
        )
    }
    val openConversation = { talk.close(); open(Sections.JARVIS) }
    val go: (String) -> Unit = { id ->
        board.editing = false
        // an answer that was read stays here; one still on its way follows the user into the section
        if (id == Sections.JARVIS || talk.panel != TalkPanel.ANSWER || exchange?.state == ExchangeState.ANSWERED) talk.close()
        openFresh(id)
    }
    LaunchedEffect(inSection) { if (inSection) board.editing = false }
    // only when a section is left: a turned phone and a start with the text box open run through here too
    var wasInSection by rememberSaveable { mutableStateOf(inSection) }
    LaunchedEffect(inSection) { if (TalkLogic.closesOnReturn(wasInSection, inSection, talk.panel)) talk.close(); wasInSection = inSection }
    DisposableEffect(place) { // the conversation shows everything itself
        val chat = place == Sections.JARVIS
        if (chat) talk.close()
        onDispose { if (chat) talk.close() }
    }
    val messages = AnswerProblem.entries.associateWith { problemText(it) }
    val cardOpen = talk.panel == TalkPanel.CARD
    LaunchedEffect(cardOpen) { if (cardOpen) vm.inbox.problems.collect { say(messages.getValue(it)) } }

    val motion = rememberPanelMotion(inSection)
    val holder = rememberSaveableStateHolder()
    val visit = rememberVisits(nav)

    val typing = WindowInsets.isImeVisible
    val side = inSection && TalkLogic.sideOrb(place, Sections.FRONT, Sections.JARVIS)
    val orbVisible = side && talk.panel != TalkPanel.TYPE && !typing
    val density = LocalDensity.current
    val lift = remember(place, orbVisible) { if (orbVisible && place !in WEB_PAGES) OrbLift(with(density) { SIDE_ORB_SPACE.toPx() }) else null }

    Box(Modifier.fillMaxSize().padding(padding).consumeWindowInsets(padding)) {
        if (!inSection || motion.progress < 1f) FrontPage(
            vm, talk, board, FrontLine.weather(facts.facts.today?.takeIf { it.date == now.toLocalDate().toString() }?.weather, strings),
            say = when (current?.state) {
                ExchangeState.ANSWERED -> TalkLogic.plain(current.answer!!)
                ExchangeState.OFFLINE, ExchangeState.FAILED -> exchangeText(current.state)
                else -> line
            },
            sayLabel = stringResource(
                when {
                    current?.answer != null -> R.string.front_talk_open
                    talk.questions.isNotEmpty() -> R.string.front_orb_card
                    else -> R.string.front_talk_write_cd
                },
            ),
            onSay = { if (current?.answer != null) openConversation() else if (talk.questions.isNotEmpty()) talk.showCard() else talk.write() },
            onOpen = go,
            modifier = if (inSection) Modifier.clearAndSetSemantics { } else Modifier,
        )
        if (inSection || motion.progress > 0f) GrowPanel(
            motion, board.bounds[origin] ?: board.bounds[Sections.MORE], back, title(shown),
            onBack = goBack.takeIf { inSection && nav.previous != null && nav.previous?.place != Sections.FRONT }, onClose = close,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp).imePadding(),
        ) {
            CompositionLocalProvider(LocalInPanel provides true, LocalOrbSpace provides if (orbVisible) SIDE_ORB_SPACE else 0.dp) {
                Box(Modifier.fillMaxSize().orbLift(lift)) { holder.SaveableStateProvider(shown + "#" + (visit[shown] ?: 0)) { section(shown) } }
            }
        }
        if (orbVisible) SideOrb(vm, talk) { motion.progress }
        if (side && !typing) AnswerBubble(vm, talk, exchange) { openConversation() }
        if (cardOpen) QuestionCard(
            vm, talk, bottom = if (inSection) 104.dp else 12.dp, inbox.answering,
            onOpen = { talk.close(); openCard(it) }, onAll = { talk.close(); open(Sections.INBOX) },
        )
        if (talk.panel == TalkPanel.TYPE) Box(Modifier.fillMaxSize().imePadding()) { TypeBox(talk) }
        // Back asks the handler that came last: these join when they are needed, and again after another page (with its own
        // handlers) came in below, so what lies over the page always closes before anything in the page.
        if (board.editing && !inSection) BackHandler { board.editing = false }
        if (talk.listening || talk.panel == TalkPanel.CARD || talk.panel == TalkPanel.TYPE || (inSection && talk.panel == TalkPanel.ANSWER)) key(place) {
            BackHandler { if (talk.listening) talk.cancel() else talk.close() }
        }
    }
}

@Composable
private fun problemText(p: AnswerProblem): String = stringResource(
    when (p) {
        AnswerProblem.OFFLINE -> R.string.inbox_answer_offline
        AnswerProblem.ALREADY -> R.string.inbox_answer_already
        AnswerProblem.EXPIRED -> R.string.inbox_answer_expired
        AnswerProblem.GONE -> R.string.inbox_answer_gone
        AnswerProblem.FAILED -> R.string.inbox_answer_failed
    },
)

/** "More": every section without a tile, then the tools and the settings. */
@Composable
fun MoreList(avail: (String) -> Boolean, inboxCount: Int, badges: Map<String, RowBadge>, open: (String) -> Unit) {
    val rest = TileChoice.rest(TileChoice.shown(FrontStore.tiles, avail), avail).sortedByDescending { it == Sections.INBOX }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
        rest.forEach { id -> FrontRowItem(tileTitle(id), if (id == Sections.INBOX) InboxLogic.badge(inboxCount) else null) { open(id) } }
        FrontRowItem(stringResource(R.string.front_all_apps), null) { open(FrontPages.ALL_APPS) }
        val update = badges.values.any { it == RowBadge.NEEDS_YOU }
        FrontRowItem(stringResource(R.string.page_settings), if (update) stringResource(R.string.badge_needs_you) else null) { open(MorePage.SETTINGS) }
    }
}

/** Page ids that only the new layout has. */
object FrontPages {
    /** The former Apps tab: search, tools, setup and help. */
    const val ALL_APPS = "all_apps"

    /** Settings > Start screen. */
    const val SETTINGS = "front_page"
}

/** One row of the kiosk's panels: 56 dp, rounded, name left and a small value right. */
@Composable
internal fun FrontRowItem(text: String, value: String?, onClick: () -> Unit) {
    val shape = Jarvis.Control
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(shape).background(Front.High)
            .clickable(role = Role.Button, onClick = onClick).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(text, Modifier.weight(1f), style = frontText(17f), color = Front.Text)
        if (value != null) Text(value, style = frontText(15f), color = Jarvis.Warn)
    }
}

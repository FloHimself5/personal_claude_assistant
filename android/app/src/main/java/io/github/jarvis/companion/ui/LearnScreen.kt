package io.github.jarvis.companion.ui

import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
import android.speech.tts.TextToSpeech
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.LearnCard
import io.github.jarvis.companion.data.LearnLogic
import io.github.jarvis.companion.data.LearnProgress
import io.github.jarvis.companion.data.LearnSession
import io.github.jarvis.companion.data.LearnSettings
import io.github.jarvis.companion.data.LearnToday
import io.github.jarvis.companion.data.Rating
import io.github.jarvis.companion.data.SessionPhase
import java.util.Locale
import io.github.jarvis.companion.ui.kit.Switch
import androidx.compose.material3.IconButton
import androidx.compose.material3.Icon
import io.github.jarvis.companion.ui.kit.LineIcons
import androidx.compose.foundation.horizontalScroll
import androidx.compose.ui.unit.sp

private val TABS = listOf(R.string.ui_tab_today, R.string.ui_tab_vocab, R.string.ui_tab_progress, R.string.ui_tab_settings)

/** Speaks French locally with Android's TextToSpeech (the API provides no audio URLs). */
@Composable
private fun rememberFrenchSpeaker(): (String) -> Unit {
    val ctx = LocalContext.current
    var tts by remember { androidx.compose.runtime.mutableStateOf<TextToSpeech?>(null) }
    DisposableEffect(Unit) {
        var engine: TextToSpeech? = null
        engine = TextToSpeech(ctx.applicationContext) { status ->
            if (status == TextToSpeech.SUCCESS) {
                engine?.language = Locale.FRANCE
                tts = engine
            }
        }
        onDispose { engine?.stop(); engine?.shutdown(); tts = null }
    }
    return { text -> tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "learn") }
}

@Composable
fun LearnScreen(learn: LearnController, onChat: (String) -> Unit, onStartPlacement: (String) -> Unit = onChat, modifier: Modifier = Modifier) {
    val ui by learn.state.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableIntStateOf(0) }
    val speak = rememberFrenchSpeaker()
    LaunchedEffect(Unit) { learn.refresh() }
    LaunchedEffect(tab) {
        if (tab == 1) learn.loadVocab()
        if (tab == 2) learn.loadProgress()
    }
    val session = ui.session
    BackHandler(enabled = session != null) { learn.endSession() }
    Column(modifier.fillMaxSize()) {
        when {
            ui.off -> Note(stringResource(R.string.lrn_off))
            session != null -> SessionView(session, learn, speak, onChat)
            else -> {
                Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TABS.forEachIndexed { i, t -> Pill(stringResource(t), selected = tab == i) { tab = i } }
                }
                ui.error?.let { Text(it, Modifier.padding(16.dp), color = MaterialTheme.colorScheme.error) }
                AsOfMarker(ui.asOf, ui.stale)
                if (tab == 1) {
                    VocabPane(ui, learn, speak, Modifier.weight(1f).fillMaxWidth())
                } else {
                    Column(
                        Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        when (tab) {
                            0 -> ui.today?.let { TodayPane(it, learn, onChat, onStartPlacement) } ?: MonoLabel(stringResource(R.string.ui_loading))
                            2 -> ui.progress?.let { ProgressPane(it) } ?: MonoLabel(stringResource(R.string.ui_loading))
                            else -> ui.settings?.let { SettingsPane(it, learn) } ?: MonoLabel(stringResource(R.string.ui_loading))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Note(text: String) = Text(text, Modifier.padding(16.dp), color = Jarvis.TextMuted)

@Composable
private fun GoalRing(pct: Int, label: String, modifier: Modifier = Modifier) {
    Box(modifier.size(96.dp), contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) {
            val w = 9.dp.toPx()
            val inset = w / 2
            val sz = Size(size.width - w, size.height - w)
            drawArc(Jarvis.BorderSoft, 0f, 360f, false, Offset(inset, inset), sz, style = Stroke(w))
            drawArc(Jarvis.Accent, -90f, 360f * pct / 100f, false, Offset(inset, inset), sz, style = Stroke(w, cap = StrokeCap.Round))
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(stringResource(R.string.ui_percent, pct), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            Text(label, style = Jarvis.Label.copy(fontSize = 11.sp), color = Jarvis.TextMuted)
        }
    }
}

@Composable
private fun TodayPane(t: LearnToday, learn: LearnController, onChat: (String) -> Unit, onStartPlacement: (String) -> Unit) {
    GlassCard(Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                MonoLabel(stringResource(R.string.ui_streak))
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Icon(LineIcons.Flame, null, Modifier.size(26.dp), tint = Jarvis.On)
                    Text("${t.streak.current}", style = MaterialTheme.typography.headlineMedium, color = Jarvis.Text)
                    if (t.streak.freezes > 0) {
                        Icon(LineIcons.Snow, null, Modifier.padding(start = 6.dp).size(24.dp), tint = Jarvis.TextMuted)
                        Text("${t.streak.freezes}", style = MaterialTheme.typography.headlineMedium, color = Jarvis.Text)
                    }
                }
                Text(stringResource(R.string.ui_learn_best, t.streak.best, t.level), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                if (LearnLogic.streakAtRisk(t)) {
                    Pill(stringResource(R.string.learn_five_min), Modifier.padding(top = 6.dp), enabled = LearnLogic.canStart(t)) { learn.startShortSession() }
                }
            }
            GoalRing(LearnLogic.goalPct(t), LearnLogic.goalLabel(t, LocalContext.current.appStrings()))
        }
    }
    Pill(LearnLogic.startLabel(t, LocalContext.current.appStrings()), Modifier.fillMaxWidth(), strong = true, enabled = LearnLogic.canStart(t)) { learn.startSession() }
    if (!t.placed) {
        GlassCard(Modifier.fillMaxWidth()) {
            Text(stringResource(R.string.ui_not_placed_yet), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
            Text(stringResource(R.string.ui_a_short_chat_with_jarvis_f), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            Pill(stringResource(R.string.ui_find_my_level), Modifier.padding(top = 8.dp)) { onStartPlacement(LearnLogic.PLACEMENT_PROMPT) }
        }
    }
}

@Composable
fun LearnTodayCard(t: LearnToday, modifier: Modifier = Modifier, onOpen: () -> Unit) {
    GlassCard(modifier, onClick = onOpen) {
        MonoLabel(stringResource(R.string.sec_learn_title), color = Jarvis.Accent)
        Text(LearnLogic.cardText(t, LocalContext.current.appStrings()), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
    }
}

@Composable
private fun SessionView(s: LearnSession, learn: LearnController, speak: (String) -> Unit, onChat: (String) -> Unit) {
    Column(Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        LinearProgressIndicator(progress = { s.progress }, Modifier.fillMaxWidth(), color = Jarvis.Accent, trackColor = Jarvis.BorderSoft)
        when (s.phase) {
            SessionPhase.REVIEW -> s.current?.let { ReviewCard(it, s.flipped, learn, speak) }
            SessionPhase.NEW_ITEM -> {
                val n = s.newItem!!
                GlassCard(Modifier.fillMaxWidth().weight(1f)) {
                    MonoLabel(stringResource(R.string.badge_new), color = Jarvis.Accent)
                    Text(n.front, style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text, modifier = Modifier.padding(top = 8.dp))
                    Text(n.back, style = MaterialTheme.typography.titleMedium, color = Jarvis.TextMuted)
                    if (n.example.isNotEmpty()) Text(n.example, Modifier.padding(top = 12.dp), color = Jarvis.Text)
                    Row(Modifier.padding(top = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        IconButton({ speak(n.front) }) { Icon(LineIcons.Sound, stringResource(R.string.jt_speak_listen), tint = Jarvis.TextMuted) }
                        // The API sends no word glosses: ask Jarvis about the word instead.
                        Pill(stringResource(R.string.shortcut_ask)) { learn.endSession(); onChat(LearnLogic.askAboutWord(n.front)) }
                    }
                }
                Pill(stringResource(R.string.ui_got_it), Modifier.fillMaxWidth(), strong = true) { learn.finishNew() }
            }
            SessionPhase.DONE -> Summary(s, learn)
        }
    }
}

@Composable
private fun androidx.compose.foundation.layout.ColumnScope.ReviewCard(c: LearnCard, flipped: Boolean, learn: LearnController, speak: (String) -> Unit) {
    GlassCard(Modifier.fillMaxWidth().weight(1f), onClick = { if (!flipped) learn.flip() }) {
        Box(Modifier.fillMaxSize()) {
            Column(Modifier.align(Alignment.Center), horizontalAlignment = Alignment.CenterHorizontally) {
                Text(c.front, style = MaterialTheme.typography.headlineMedium, color = Jarvis.Text, textAlign = TextAlign.Center)
                if (flipped) {
                    Text(c.back, Modifier.padding(top = 16.dp), style = MaterialTheme.typography.titleLarge, color = Jarvis.Accent, textAlign = TextAlign.Center)
                    if (c.example.isNotEmpty()) Text(c.example, Modifier.padding(top = 8.dp), color = Jarvis.TextMuted, textAlign = TextAlign.Center)
                } else {
                    MonoLabel(stringResource(R.string.ui_tap_to_flip), Modifier.padding(top = 16.dp))
                }
            }
            IconButton({ speak(c.front) }, Modifier.align(Alignment.TopEnd)) { Icon(LineIcons.Sound, stringResource(R.string.jt_speak_listen), tint = Jarvis.TextMuted) }
        }
    }
    if (flipped) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Rating.ALL.forEach { (r, _) -> Pill(stringResource(ratingLabel(r)), Modifier.weight(1f), strong = r >= Rating.GOOD) { learn.rate(r) } }
        }
    } else {
        Pill(stringResource(R.string.ui_show_answer), Modifier.fillMaxWidth(), strong = true) { learn.flip() }
    }
}

@Composable
private fun androidx.compose.foundation.layout.ColumnScope.Summary(s: LearnSession, learn: LearnController) {
    GlassCard(Modifier.fillMaxWidth().weight(1f)) {
        MonoLabel(stringResource(R.string.ui_session_done), color = Jarvis.Ok)
        Text(stringResource(R.string.ui_xp_plus, s.xp), style = MaterialTheme.typography.headlineMedium, color = Jarvis.Text, modifier = Modifier.padding(top = 8.dp))
        Text(stringResource(R.string.ui_learn_reviewed, s.rated.size), color = Jarvis.TextMuted)
        Text(
            stringResource(R.string.lrn_streak, s.streak) + if (s.streakGain > 0) " (+${s.streakGain})" else "",
            Modifier.padding(top = 8.dp),
            color = Jarvis.Text,
        )
        if (s.mistakes.isNotEmpty()) {
            MonoLabel(stringResource(R.string.ui_mistakes_cards), Modifier.padding(top = 16.dp, bottom = 4.dp), color = Jarvis.Warn)
            s.mistakes.forEach { Text("${it.front} → ${it.back}", color = Jarvis.Text) }
        }
    }
    Pill(stringResource(R.string.ui_done), Modifier.fillMaxWidth(), strong = true) { learn.endSession() }
}

@Composable
private fun ProgressPane(p: LearnProgress) {
    GlassCard(Modifier.fillMaxWidth()) {
        MonoLabel(stringResource(R.string.ui_activity_12_weeks))
        Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(3.dp)) {
            LearnLogic.activityWeeks(p.activity).forEach { week ->
                Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    week.forEach { d ->
                        Box(
                            Modifier.size(15.dp).background(
                                if (d == null) Color.Transparent else Jarvis.Accent.copy(alpha = 0.08f + 0.23f * d.intensity.coerceIn(0, 4)),
                                androidx.compose.foundation.shape.RoundedCornerShape(3.dp),
                            ),
                        )
                    }
                }
            }
        }
    }
    GlassCard(Modifier.fillMaxWidth()) {
        MonoLabel(stringResource(R.string.ui_level_per_skill))
        FlowRow(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            LearnLogic.SKILLS.forEach { sk ->
                Text(
                    "${stringResource(skillLabel(sk))} ${p.levels[sk] ?: "–"}",
                    Modifier.background(Jarvis.Accent.copy(alpha = 0.14f), Jarvis.Pill).padding(horizontal = 12.dp, vertical = 6.dp),
                    color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
    }
    GlassCard(Modifier.fillMaxWidth()) {
        MonoLabel(stringResource(R.string.ui_this_week))
        val w = p.week
        Text(
            stringResource(R.string.ui_learn_week_detail, w.minutes.toInt(), w.newWords, w.recallPct?.let { stringResource(R.string.ui_percent, it) } ?: "–"),
            Modifier.padding(top = 6.dp),
            color = Jarvis.Text,
        )
        Text(stringResource(R.string.ui_learn_week_line, w.sessions, w.reviews, w.xp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    }
    GlassCard(Modifier.fillMaxWidth()) {
        MonoLabel(stringResource(R.string.ui_due_next_7_days))
        val fr = LearnLogic.barFractions(p.forecast.map { it.second })
        Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.Bottom) {
            p.forecast.forEachIndexed { i, (day, n) ->
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Text("$n", style = Jarvis.Label, color = Jarvis.TextMuted)
                    Box(Modifier.width(22.dp).height((4 + 56 * fr[i]).dp).background(Jarvis.Accent.copy(alpha = 0.6f), androidx.compose.foundation.shape.RoundedCornerShape(4.dp)))
                    Text(if (i == 0) stringResource(R.string.lrn_now) else LearnLogic.weekday(day, java.util.Locale.getDefault()), style = Jarvis.Label, color = Jarvis.TextMuted)
                }
            }
        }
    }
}

@Composable
private fun SwitchRow(label: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), color = Jarvis.Text)
        Switch(
            checked, onChange,
        )
    }
}

@Composable
private fun SettingsPane(s: LearnSettings, learn: LearnController) {
    GlassCard(Modifier.fillMaxWidth()) {
        MonoLabel(stringResource(R.string.ui_french_surfaces))
        LearnLogic.SURFACES.forEach { sf ->
            SwitchRow(stringResource(surfaceLabel(sf)), sf in s.surfaces) { learn.saveSettings(s.copy(surfaces = LearnLogic.toggle(s.surfaces, sf))) }
        }
        SwitchRow(stringResource(R.string.lrn_full_switch), s.fullSwitch) { learn.saveSettings(s.copy(fullSwitch = it)) }
    }
    GlassCard(Modifier.fillMaxWidth()) {
        MonoLabel(stringResource(R.string.ui_french_days))
        FlowRow(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            LearnLogic.DAYS.forEach { d ->
                Pill(LearnLogic.weekday(java.time.LocalDate.of(2024, 1, LearnLogic.DAYS.indexOf(d) + 1).toString(), java.util.Locale.getDefault()), selected = d in s.frenchDays) { learn.saveSettings(s.copy(frenchDays = LearnLogic.toggle(s.frenchDays, d))) }
            }
        }
    }
    GlassCard(Modifier.fillMaxWidth()) {
        SwitchRow(stringResource(R.string.lrn_streak_rescue), s.rescueSwitch) { learn.saveSettings(s.copy(rescueSwitch = it)) }
        MonoLabel(stringResource(R.string.ui_daily_goal_minutes), Modifier.padding(top = 8.dp))
        Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            LearnLogic.GOALS.forEach { g -> Pill("$g", selected = s.dailyGoalMin == g) { learn.saveSettings(s.copy(dailyGoalMin = g)) } }
        }
        Text(stringResource(R.string.ui_rescue_hour_and_quizzes_pe),
            Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
        )
    }
}

private fun ratingLabel(r: Int) = when (r) {
    Rating.AGAIN -> R.string.lrn_rate_again
    Rating.HARD -> R.string.lrn_rate_hard
    Rating.GOOD -> R.string.lrn_rate_good
    else -> R.string.lrn_rate_easy
}

private fun skillLabel(sk: String) = when (sk) {
    "read" -> R.string.lrn_skill_read
    "listen" -> R.string.lrn_skill_listen
    "speak" -> R.string.lrn_skill_speak
    else -> R.string.lrn_skill_write
}

private fun surfaceLabel(sf: String) = when (sf) {
    "chat" -> R.string.lrn_surface_chat
    "briefing" -> R.string.lrn_surface_briefing
    "notifications" -> R.string.lrn_surface_notifications
    "widgets" -> R.string.lrn_surface_widgets
    else -> R.string.lrn_surface_voice
}

package io.github.jarvis.companion.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.LiveRules
import io.github.jarvis.companion.data.NowChip
import io.github.jarvis.companion.data.NowInput
import io.github.jarvis.companion.data.NowStrip
import io.github.jarvis.companion.widget.LatestMessage
import kotlinx.coroutines.delay
import java.time.LocalDate
import java.time.LocalTime

/** Wall clock (epoch ms) refreshed every 30 s: enough for leave-by windows and the morning briefing. */
@Composable
private fun rememberWallClock(): Long {
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) {
        while (true) {
            now = System.currentTimeMillis()
            delay(30_000)
        }
    }
    return now
}

/**
 * The Jarvis tab's "Now" strip: up to three chips for what matters right now ([NowStrip.select]), gone when nothing
 * does. Data: jobs, the live leave-by, the Today feed and the latest message from the other instance.
 */
@Composable
fun NowStripRow(state: UiState, vm: AppViewModel, visible: Boolean, onNeedsYou: (LiveJob) -> Unit) {
    val ctx = LocalContext.current
    val features = state.status?.features.orEmpty()
    val now = rememberWallClock()
    val live = rememberLiveLeave()
    val today by vm.today.state.collectAsStateWithLifecycle()
    LaunchedEffect(state.connected) { if (state.connected) vm.today.refresh(force = false) }
    // latest message from the other Jarvis, re-read every two minutes while connected
    val messagesOn = features["messages"] == true
    var latest by remember { mutableStateOf<LatestMessage?>(null) }
    LaunchedEffect(messagesOn, state.connected) {
        while (messagesOn && state.connected) {
            latest = vm.latestMessage()
            delay(120_000)
        }
        if (!messagesOn) latest = null
    }
    // chips tapped this session stay away (the server catches up on its next refresh)
    var dismissed by remember { mutableStateOf(setOf<String>()) }
    val day = LocalDate.now().toString()
    val unread = latest?.takeIf { it.unread && "msg:${it.person}|${it.text}" !in dismissed }
    val chips = NowStrip.select(
        NowInput(
            jobs = state.jobs,
            liveLeaveAt = live?.departAt,
            today = today.data?.items.orEmpty(),
            unreadFrom = unread?.person,
            briefing = features["briefing"] != false && "brief:$day" !in dismissed,
            nowMs = now,
            hour = LocalTime.now().hour,
        ),
    ).filterNot { it is NowChip.Todos && "todos:$day" in dismissed }

    AnimatedVisibility(
        visible = visible && chips.isNotEmpty(),
        enter = fadeIn(tween(motionMs(200))) + expandVertically(tween(motionMs(200))),
        exit = fadeOut(tween(motionMs(160))) + shrinkVertically(tween(motionMs(160))),
    ) {
        Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
        ) {
            chips.forEach { chip ->
                when (chip) {
                    is NowChip.NeedsYou -> NowPill(
                        if (chip.count == 1) stringResource(R.string.jt_now_needs_you, chip.first.agent)
                        else stringResource(R.string.jt_now_needs_you_many, chip.count),
                        Jarvis.Warn,
                    ) { onNeedsYou(chip.first) }
                    is NowChip.LeaveBy -> NowPill(stringResource(R.string.jt_now_leave, LiveRules.clock(chip.departAt)), Jarvis.Warn) {
                        vm.send(ctx.getString(R.string.jt_qa_leave_prompt))
                    }
                    is NowChip.Message -> NowPill(stringResource(R.string.jt_now_message, chip.person), Jarvis.Accent) {
                        unread?.let { dismissed = dismissed + "msg:${it.person}|${it.text}" }
                        vm.send(ctx.getString(R.string.jt_now_message_prompt, chip.person))
                    }
                    NowChip.Briefing -> NowPill(stringResource(R.string.jt_now_briefing), null) {
                        dismissed = dismissed + "brief:$day"
                        vm.send("/routine run briefing")
                    }
                    is NowChip.Todos -> NowPill(stringResource(R.string.jt_now_todos, chip.open), null) {
                        dismissed = dismissed + "todos:$day"
                        vm.send("/todos")
                    }
                }
            }
        }
    }
}

/** A chip of the strip; [tint] colours the border and text (warn for things waiting on you), null = the plain pill. */
@Composable
private fun NowPill(text: String, tint: Color?, onClick: () -> Unit) {
    val color = tint ?: Jarvis.Border
    Box(
        Modifier
            .clip(Jarvis.Pill)
            .background(tint?.copy(alpha = 0.08f) ?: Color.Transparent, Jarvis.Pill)
            .border(1.dp, if (tint != null) color.copy(alpha = 0.6f) else color, Jarvis.Pill)
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 7.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text,
            style = MaterialTheme.typography.labelLarge.copy(fontWeight = FontWeight.Medium),
            color = tint ?: Jarvis.Text,
            maxLines = 1,
        )
    }
}

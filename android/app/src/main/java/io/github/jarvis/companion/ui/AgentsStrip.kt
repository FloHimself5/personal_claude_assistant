package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.os.SystemClock
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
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
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.jarvis.companion.data.Jobs
import io.github.jarvis.companion.data.LiveJob
import kotlinx.coroutines.delay

/** Device clock (elapsedRealtime) ticking once a second while [running]. */
@Composable
fun rememberTicker(running: Boolean): Long {
    var now by remember { mutableLongStateOf(SystemClock.elapsedRealtime()) }
    LaunchedEffect(running) {
        while (running) {
            now = SystemClock.elapsedRealtime()
            delay(1_000)
        }
    }
    return now
}

fun jobColor(job: LiveJob): Color = when {
    job.needsYou || job.interrupted -> Jarvis.Warn
    job.done -> Jarvis.Ok
    !job.active -> Jarvis.Error
    else -> Jarvis.Accent
}

/**
 * Compact strip of sub-agents under the orb (the Jarvis tab passes running/waiting jobs only): a pill per job (pulsing dot, agent · mode, timer,
 * current activity). [onNeedsYou] for a job waiting on the user (scroll to its card); else [onOpen].
 */
@Composable
fun AgentsStrip(jobs: List<LiveJob>, onOpen: (LiveJob) -> Unit, onNeedsYou: (LiveJob) -> Unit) {
    AnimatedVisibility(
        visible = jobs.isNotEmpty(),
        enter = fadeIn(tween(motionMs(200))) + expandVertically(tween(motionMs(200))),
        exit = fadeOut(tween(motionMs(200))) + shrinkVertically(tween(motionMs(200))),
    ) {
        val now = rememberTicker(jobs.any { it.active })
        Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            jobs.forEach { job -> AgentPill(job, now) { if (job.needsYou) onNeedsYou(job) else onOpen(job) } }
        }
    }
}

/** One job as a pill; [modifier] sets the width (strip: compact, Today: full width). */
@Composable
fun AgentPill(job: LiveJob, now: Long, modifier: Modifier = Modifier.widthIn(min = 150.dp, max = 240.dp), onClick: () -> Unit) {
    val color = jobColor(job)
    val shape = RoundedCornerShape(14.dp)
    val stateText = Jobs.state(job, LocalContext.current.appStrings())
    Column(
        modifier
            .clip(shape)
            .background(color.copy(alpha = 0.08f), shape)
            .border(1.dp, color.copy(alpha = 0.45f), shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 7.dp)
            .semantics { contentDescription = "${job.label}: $stateText" },
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusDot(job, color)
            Spacer(Modifier.width(7.dp))
            Text(
                job.label,
                style = MaterialTheme.typography.labelLarge.copy(fontWeight = FontWeight.SemiBold),
                color = Jarvis.Text,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = false),
            )
            Spacer(Modifier.width(8.dp))
            Text(
                when {
                    job.done -> "✓"
                    job.interrupted -> "⏸"
                    !job.active -> "✗"
                    else -> Jobs.clock(job.elapsedAt(now))
                },
                style = Jarvis.Label,
                color = if (job.active) Jarvis.TextMuted else color,
                maxLines = 1,
            )
        }
        val line = when {
            job.needsYou -> stringResource(R.string.jt_job_needs_you)
            job.done -> stringResource(R.string.jt_job_done)
            job.interrupted -> stringResource(R.string.ui_job_interrupted)
            !job.active -> job.status
            job.resumed && job.activity.isBlank() && job.note.isBlank() -> stringResource(R.string.ui_job_resumed)
            else -> job.activity.ifBlank { job.note.ifBlank { stringResource(R.string.jt_job_starting) } }
        }
        Text(
            line,
            style = Jarvis.Label.copy(letterSpacing = 0.02.sp),
            color = if (job.needsYou) Jarvis.Warn else Jarvis.TextMuted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(start = 15.dp, top = 2.dp),
        )
    }
}

@Composable
private fun StatusDot(job: LiveJob, color: Color) {
    val reduced = LocalReducedMotion.current
    val alpha = if (job.active && !reduced) {
        val t = rememberInfiniteTransition(label = "dot")
        t.animateFloat(0.35f, 1f, infiniteRepeatable(tween(if (job.needsYou) 600 else 1100), RepeatMode.Reverse), label = "a").value
    } else 1f
    GlowDot(Modifier.size(8.dp).alpha(alpha), color = color)
}

/** Details of one job: task, live activity log, counters, Cancel (with confirmation). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun JobSheet(job: LiveJob, onCancel: () -> Unit, onDismiss: () -> Unit) {
    var confirm by remember { mutableStateOf(false) }
    val now = rememberTicker(job.active)
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 16.dp).navigationBarsPadding()) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusDot(job, jobColor(job))
                Spacer(Modifier.width(8.dp))
                MonoLabel("${job.label} · ${Jobs.state(job, LocalContext.current.appStrings())}", color = jobColor(job))
            }
            Text(job.title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text, modifier = Modifier.padding(top = 8.dp))
            MonoLabel(
                "${Jobs.clock(job.elapsedAt(now))} · ${job.turns} turns · ${job.toolCalls} tools",
                Modifier.padding(top = 6.dp),
            )
            if (job.note.isNotBlank()) Text(job.note, color = Jarvis.Accent, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 6.dp))
            if (job.text.isNotBlank()) {
                Text("“${job.text}”", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 8.dp))
            }
            MonoLabel(stringResource(R.string.ui_activity), Modifier.padding(top = 14.dp, bottom = 4.dp))
            Column(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(Jarvis.Surface).padding(10.dp),
                verticalArrangement = Arrangement.spacedBy(3.dp),
            ) {
                if (job.log.isEmpty()) Text(stringResource(R.string.ui_nothing_yet), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                job.log.reversed().forEachIndexed { i, a ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(5.dp).background(if (i == 0 && job.active) Jarvis.Accent else Jarvis.BorderSoft, CircleShape))
                        Spacer(Modifier.width(8.dp))
                        Text(
                            a.text,
                            fontFamily = Jarvis.Mono,
                            fontSize = 12.sp,
                            color = if (i == 0) Jarvis.Text else Jarvis.TextMuted,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
            if (job.active) {
                Row(Modifier.fillMaxWidth().padding(top = 14.dp), horizontalArrangement = Arrangement.End) {
                    Pill(stringResource(R.string.ui_cancel_task)) { confirm = true }
                }
            }
        }
    }
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text(stringResource(R.string.ui_cancel_agent, job.agent)) },
            text = { Text(stringResource(R.string.ui_the_sub_agent_stops_now_wo)) },
            confirmButton = { TextButton(onClick = { confirm = false; onCancel(); onDismiss() }) { Text(stringResource(R.string.ui_cancel_task), color = Jarvis.Error) } },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text(stringResource(R.string.ui_keep_running)) } },
            containerColor = Jarvis.Panel,
        )
    }
}

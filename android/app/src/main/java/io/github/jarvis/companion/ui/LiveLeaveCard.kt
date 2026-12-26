package io.github.jarvis.companion.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.LiveLeave
import io.github.jarvis.companion.data.LiveRules
import io.github.jarvis.companion.data.LiveStore
import io.github.jarvis.companion.notify.LiveNotifier
import kotlinx.coroutines.delay
import androidx.compose.ui.graphics.Color

/** The live leave-by shown at the top of Today, from the same data as the notification; null when none. */
@Composable
fun rememberLiveLeave(): LiveLeave? {
    val ctx = LocalContext.current
    val stored by LiveStore.state.collectAsStateWithLifecycle()
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(stored) {
        LiveStore.current(ctx) // loads the stored one on a cold start
        while (stored != null) {
            now = System.currentTimeMillis()
            delay(15_000)
        }
    }
    return stored?.takeIf { LiveRules.visible(it, now, LiveStore.skippedIds(ctx)) }
}

@Composable
fun LiveLeaveCard(live: LiveLeave, onRoute: () -> Unit, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(live.id) {
        while (true) {
            now = System.currentTimeMillis()
            delay(15_000)
        }
    }
    val headline = LiveRules.headline(live, stringResource(R.string.live_leave), stringResource(R.string.live_from))
    val status = when (LiveRules.onTime(live)) {
        true -> stringResource(R.string.live_on_time)
        false -> stringResource(R.string.live_delay, live.delayMin ?: 0)
        null -> ""
    }
    val arrive = live.arriveAt?.let { stringResource(R.string.live_arrive, LiveRules.clock(it)) }.orEmpty()
    val warn = LiveRules.onTime(live) == false
    GlassCard(modifier.fillMaxWidth(), tone = if (warn) Jarvis.Warn else Color.Unspecified) {
        MonoLabel(stringResource(R.string.live_in, LiveRules.minutesLeft(live, now)), color = if (warn) Jarvis.Warn else Jarvis.Accent)
        Text(headline, Modifier.padding(top = 2.dp), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
        val sub = listOf(status, arrive).filter { it.isNotEmpty() }.joinToString(" · ")
        if (sub.isNotEmpty()) Text(sub, style = MaterialTheme.typography.bodySmall, color = if (warn) Jarvis.Warn else Jarvis.TextMuted)
        LinearProgressIndicator(
            progress = { LiveRules.progress(live, now) / 100f },
            modifier = Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 8.dp),
            color = if (warn) Jarvis.Warn else Jarvis.Accent,
            trackColor = Jarvis.BorderSoft,
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Pill(stringResource(R.string.live_route), strong = true, onClick = onRoute)
            LiveRules.navigateUri(live)?.let { uri ->
                Pill(stringResource(R.string.live_navigate)) {
                    runCatching {
                        ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(uri)).setPackage("com.google.android.apps.maps").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    }
                }
            }
            Pill(stringResource(R.string.live_skip)) { LiveNotifier.skip(ctx, live.id) }
        }
    }
}

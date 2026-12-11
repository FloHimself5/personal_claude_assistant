package io.github.jarvis.companion.ui

import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
import android.Manifest
import android.content.Intent
import android.os.Build
import android.provider.Settings
import android.text.format.DateUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.location.LocationController
import io.github.jarvis.companion.notify.Notifier
import io.github.jarvis.companion.notify.NotifyRules
import io.github.jarvis.companion.notify.NotifySettings
import io.github.jarvis.companion.voice.SpokenSettings

@Composable
fun NotificationsSection(vm: AppViewModel) {
    val ctx = LocalContext.current
    val settings = remember { NotifySettings.get(ctx) }
    val conn by settings.state.collectAsStateWithLifecycle()
    var tick by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    val canPost = remember(tick) { Notifier.canPost(ctx) }
    val battery = remember(tick) { LocationController.ignoresBatteryOptimizations(ctx) }
    val permLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { tick++ }

    Text(stringResource(R.string.nt_title), style = MaterialTheme.typography.titleMedium)
    val spoken = remember { SpokenSettings.get(ctx) }
    val autoPlay by spoken.autoPlay.collectAsStateWithLifecycle()
    ClearListItem(
        headlineContent = { Text(stringResource(R.string.nt_autoplay)) },
        supportingContent = { Text(stringResource(R.string.nt_autoplay_sub)) },
        trailingContent = { Switch(checked = autoPlay, onCheckedChange = { spoken.setAutoPlay(it) }) },
    )
    val wake = remember { io.github.jarvis.companion.briefing.WakeSettings.get(ctx) }
    var wakeOn by remember { mutableStateOf(wake.enabled) }
    ClearListItem(
        headlineContent = { Text(stringResource(R.string.nt_wake)) },
        supportingContent = {
            Text(stringResource(R.string.nt_wake_sub))
        },
        trailingContent = { Switch(checked = wakeOn, onCheckedChange = { wakeOn = it; wake.enabled = it }) },
    )
    ClearListItem(
        headlineContent = { Text(stringResource(R.string.nt_bg)) },
        supportingContent = {
            Text(
                when {
                    !conn.enabled -> stringResource(R.string.nt_bg_off)
                    conn.connected -> stringResource(R.string.nt_bg_on) + (conn.lastEventMs?.let { stringResource(R.string.nt_bg_event, DateUtils.getRelativeTimeSpanString(it).toString()) } ?: "")
                    else -> stringResource(R.string.nt_bg_retry) + (conn.lastError?.let { " ($it)" } ?: "")
                },
            )
        },
        trailingContent = { Switch(checked = conn.enabled, onCheckedChange = { vm.setBackgroundConnection(it) }) },
    )
    Text(stringResource(R.string.nt_channels), style = MaterialTheme.typography.titleSmall)
    Notifier.CHANNEL_NAMES.forEach { (id, name) ->
        ClearListItem(
            headlineContent = { Text(stringResource(when (id) { NotifyRules.NOW -> R.string.nt_ch_now; NotifyRules.FOR_YOU -> R.string.nt_ch_for_you; else -> R.string.nt_ch_whenever })) },
            supportingContent = {
                Text(
                    when (id) {
                        NotifyRules.NOW -> stringResource(R.string.nt_ch_now_sub)
                        NotifyRules.FOR_YOU -> stringResource(R.string.nt_ch_for_you_sub)
                        else -> stringResource(R.string.nt_ch_whenever_sub)
                    },
                )
            },
            trailingContent = {
                Row {
                    OutlinedButton(onClick = { Notifier.ensureChannels(ctx); Notifier.test(ctx, id) }, enabled = canPost) { Text(stringResource(R.string.nt_test)) }
                    TextButton(onClick = {
                        runCatching {
                            Notifier.ensureChannels(ctx)
                            ctx.startActivity(
                                Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName)
                                    .putExtra(Settings.EXTRA_CHANNEL_ID, id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                            )
                        }
                    }) { Text(stringResource(R.string.nt_channel)) }
                }
            },
        )
    }
    if (!canPost) {
        OutlinedButton(onClick = {
            if (Build.VERSION.SDK_INT >= 33) permLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            else runCatching {
                ctx.startActivity(
                    Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                )
            }
        }) { Text(stringResource(R.string.nt_allow)) }
    }
    Text(
        stringResource(R.string.nt_footer, stringResource(if (battery) R.string.nt_footer_ok else R.string.nt_footer_battery)),
        style = MaterialTheme.typography.bodySmall,
    )
}

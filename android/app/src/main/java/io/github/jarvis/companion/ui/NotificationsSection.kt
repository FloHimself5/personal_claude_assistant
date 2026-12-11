package io.github.jarvis.companion.ui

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

    Text("Notifications", style = MaterialTheme.typography.titleMedium)
    val spoken = remember { SpokenSettings.get(ctx) }
    val autoPlay by spoken.autoPlay.collectAsStateWithLifecycle()
    ClearListItem(
        headlineContent = { Text("Auto-play spoken replies") },
        supportingContent = { Text("Play Jarvis's answer aloud after you ask by push-to-talk (needs spoken replies on the server)") },
        trailingContent = { Switch(checked = autoPlay, onCheckedChange = { spoken.setAutoPlay(it) }) },
    )
    val wake = remember { io.github.jarvis.companion.briefing.WakeSettings.get(ctx) }
    var wakeOn by remember { mutableStateOf(wake.enabled) }
    ClearListItem(
        headlineContent = { Text("Morning brief on wake-up") },
        supportingContent = {
            Text("Deliver the brief when you dismiss the alarm or first unlock the phone in the morning. Only \"woke at\" is sent to Jarvis, nothing else.")
        },
        trailingContent = { Switch(checked = wakeOn, onCheckedChange = { wakeOn = it; wake.enabled = it }) },
    )
    ClearListItem(
        headlineContent = { Text("Background connection") },
        supportingContent = {
            Text(
                when {
                    !conn.enabled -> "Off: you only see new messages when the app is open"
                    conn.connected -> "Connected" + (conn.lastEventMs?.let { " · last event " + DateUtils.getRelativeTimeSpanString(it) } ?: "")
                    else -> "Reconnecting…" + (conn.lastError?.let { " ($it)" } ?: "")
                },
            )
        },
        trailingContent = { Switch(checked = conn.enabled, onCheckedChange = { vm.setBackgroundConnection(it) }) },
    )
    Text("Benachrichtigungen", style = MaterialTheme.typography.titleSmall)
    Notifier.CHANNEL_NAMES.forEach { (id, name) ->
        ClearListItem(
            headlineContent = { Text(name) },
            supportingContent = {
                Text(
                    when (id) {
                        NotifyRules.NOW -> "Freigaben, Fragen, Erinnerungen, Warnungen: Ton und Einblendung"
                        NotifyRules.FOR_YOU -> "Nachrichten, Briefing, Ergebnisse"
                        else -> "Lernen und Berichte: still"
                    },
                )
            },
            trailingContent = {
                Row {
                    OutlinedButton(onClick = { Notifier.ensureChannels(ctx); Notifier.test(ctx, id) }, enabled = canPost) { Text("Test senden") }
                    TextButton(onClick = {
                        runCatching {
                            Notifier.ensureChannels(ctx)
                            ctx.startActivity(
                                Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName)
                                    .putExtra(Settings.EXTRA_CHANNEL_ID, id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                            )
                        }
                    }) { Text("Kanal") }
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
        }) { Text("Allow notifications") }
    }
    Text(
        "Without Google push the app keeps one connection open in a foreground service (it shares the location " +
            "notification when location sharing is on). It idles between messages, but uses a little battery" +
            (if (battery) "." else "; allow the battery-optimisation exemption in the Location section so Android doesn't cut it."),
        style = MaterialTheme.typography.bodySmall,
    )
}

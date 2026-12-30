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

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.data.QuietLogic
import io.github.jarvis.companion.data.QuietPrefs
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.Column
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
import io.github.jarvis.companion.ui.kit.Switch
import io.github.jarvis.companion.ui.kit.TextField
import io.github.jarvis.companion.ui.kit.TonalButton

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
    SettingsAnchor("notifications/voice") {
        ClearListItem(
            headlineContent = { Text(stringResource(R.string.nt_autoplay)) },
            supportingContent = { Text(stringResource(R.string.nt_autoplay_sub)) },
            trailingContent = { Switch(checked = autoPlay, onCheckedChange = { spoken.setAutoPlay(it) }) },
        )
    }
    var widgetText by remember { mutableStateOf(io.github.jarvis.companion.widget.WidgetPrivacy.showText(ctx)) }
    SettingsAnchor("notifications/widgets") {
        ClearListItem(
            headlineContent = { Text(stringResource(R.string.nt_widget_text)) },
            supportingContent = { Text(stringResource(R.string.nt_widget_text_sub)) },
            trailingContent = {
                Switch(checked = widgetText, onCheckedChange = { widgetText = it; io.github.jarvis.companion.widget.WidgetPrivacy.setShowText(ctx, it) })
            },
        )
    }
    var board by remember { mutableStateOf(io.github.jarvis.companion.widget.WidgetPrivacy.board(ctx)) }
    fun setBoard(next: io.github.jarvis.companion.widget.BoardShow) { board = next; io.github.jarvis.companion.widget.WidgetPrivacy.setBoard(ctx, next) }
    SettingsAnchor("notifications/board-titles") {
        ClearListItem(
            headlineContent = { Text(stringResource(R.string.nt_board_titles)) },
            supportingContent = { Text(stringResource(R.string.nt_board_titles_sub)) },
            trailingContent = { Switch(checked = board.titles, onCheckedChange = { setBoard(board.copy(titles = it)) }) },
        )
    }
    SettingsAnchor("notifications/board-money") {
        ClearListItem(
            headlineContent = { Text(stringResource(R.string.nt_board_money)) },
            supportingContent = { Text(stringResource(R.string.nt_board_money_sub)) },
            trailingContent = { Switch(checked = board.money, onCheckedChange = { setBoard(board.copy(money = it)) }) },
        )
    }
    val recFocus = remember { io.github.jarvis.companion.voice.RecordingFocusSettings.get(ctx) }
    var pauseMedia by remember { mutableStateOf(recFocus.enabled) }
    SettingsAnchor("notifications/pause-media") {
        ClearListItem(
            headlineContent = { Text(stringResource(R.string.nt_pause_media)) },
            supportingContent = { Text(stringResource(R.string.nt_pause_media_sub)) },
            trailingContent = { Switch(checked = pauseMedia, onCheckedChange = { pauseMedia = it; recFocus.enabled = it }) },
        )
    }
    val wake = remember { io.github.jarvis.companion.briefing.WakeSettings.get(ctx) }
    var wakeOn by remember { mutableStateOf(wake.enabled) }
    SettingsAnchor("notifications/wake") {
        ClearListItem(
            headlineContent = { Text(stringResource(R.string.nt_wake)) },
            supportingContent = {
                Text(stringResource(R.string.nt_wake_sub))
            },
            trailingContent = { Switch(checked = wakeOn, onCheckedChange = { wakeOn = it; wake.enabled = it }) },
        )
    }
    val ringPrefs = remember { ctx.getSharedPreferences("ring", android.content.Context.MODE_PRIVATE) }
    var ringOthers by remember { mutableStateOf(ringPrefs.getBoolean("ring.allow_others", false)) }
    SettingsAnchor("notifications/ring") {
        ClearListItem(
            headlineContent = { Text(stringResource(R.string.nt_ring_others)) },
            supportingContent = { Text(stringResource(R.string.nt_ring_others_sub)) },
            trailingContent = { Switch(checked = ringOthers, onCheckedChange = { ringOthers = it; ringPrefs.edit().putBoolean("ring.allow_others", it).apply() }) },
        )
    }
    SettingsAnchor("notifications/background") { ClearListItem(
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
    ) }
    if (conn.enabled) {
        var quietNf by remember { mutableStateOf(settings.quietNotification) }
        ClearListItem(
            headlineContent = { Text(stringResource(R.string.nt_bg_quiet)) },
            supportingContent = { Text(stringResource(R.string.nt_bg_quiet_sub)) },
            trailingContent = { Switch(checked = quietNf, onCheckedChange = { quietNf = it; vm.setQuietConnectionNotification(it) }) },
        )
    }
    SettingsAnchor("notifications/quiet") { Column(verticalArrangement = Arrangement.spacedBy(8.dp)) { QuietHoursCard(vm) } }
    SettingsAnchor("notifications/channels") { Text(stringResource(R.string.nt_channels), style = MaterialTheme.typography.titleSmall) }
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
                    TonalButton(onClick = { Notifier.ensureChannels(ctx); Notifier.test(ctx, id) }, enabled = canPost) { Text(stringResource(R.string.nt_test)) }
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
        TonalButton(onClick = {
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

/** M18: quiet window and digest times from the server, editable (`/app/notifications`). Empty window = off. */
@Composable
private fun QuietHoursCard(vm: AppViewModel) {
    var loaded by remember { mutableStateOf<QuietPrefs?>(null) }
    var failed by remember { mutableStateOf(false) }
    var start by remember { mutableStateOf("") }
    var end by remember { mutableStateOf("") }
    var digests by remember { mutableStateOf("") }
    var msg by remember { mutableStateOf<String?>(null) }
    val invalid = stringResource(R.string.nt_quiet_invalid)
    val saved = stringResource(R.string.nt_quiet_saved)
    fun show(p: QuietPrefs) {
        loaded = p
        val (a, b) = QuietLogic.split(p.quiet)
        start = a; end = b; digests = p.digests.joinToString(", ")
    }
    LaunchedEffect(Unit) { vm.loadQuiet { p -> if (p == null) failed = true else show(p) } }
    Text(stringResource(R.string.nt_quiet_title), style = MaterialTheme.typography.titleSmall)
    Text(stringResource(R.string.nt_quiet_sub), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    if (failed) {
        Text(stringResource(R.string.nt_quiet_offline), style = MaterialTheme.typography.bodySmall, color = Jarvis.Warn)
        return
    }
    if (loaded == null) return
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        TextField(start, { start = it }, Modifier.weight(1f), label = { Text(stringResource(R.string.nt_quiet_from)) }, placeholder = { Text("22:00") }, singleLine = true)
        TextField(end, { end = it }, Modifier.weight(1f), label = { Text(stringResource(R.string.nt_quiet_to)) }, placeholder = { Text("07:00") }, singleLine = true)
    }
    TextField(
        digests, { digests = it }, Modifier.fillMaxWidth(),
        label = { Text(stringResource(R.string.nt_digest_times)) }, placeholder = { Text("12:30, 18:30") }, singleLine = true,
    )
    msg?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = Jarvis.Warn) }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Pill(stringResource(R.string.nt_quiet_save), strong = true) {
            val window = QuietLogic.window(start, end)
            val times = QuietLogic.digests(digests)
            if (window == null || times == null) { msg = invalid; return@Pill }
            vm.saveQuiet(QuietPrefs(window, times)) { p, err ->
                if (p != null) { show(p); msg = saved } else msg = err ?: invalid
            }
        }
        Pill(stringResource(R.string.nt_quiet_off)) { start = ""; end = ""; digests = ""; msg = null }
    }
}

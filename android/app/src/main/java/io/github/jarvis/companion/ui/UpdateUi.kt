package io.github.jarvis.companion.ui

import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.update.ApkInstaller
import io.github.jarvis.companion.update.UpdateController
import io.github.jarvis.companion.update.UpdatePhase
import io.github.jarvis.companion.ui.kit.Switch

/** Calm one-line banner on Today: "Update 0.x.y bereit · Installieren / Später". */
@Composable
fun UpdateBanner(update: UpdateController, modifier: Modifier = Modifier) {
    val ui by update.state.collectAsStateWithLifecycle()
    val info = ui.info
    if (info == null || (ui.snoozed && ui.phase == UpdatePhase.IDLE)) return
    GlassCard(modifier.fillMaxWidth(), tone = Jarvis.Accent) {
        UpdateBody(update, showLater = true)
    }
}

/** Shared by banner and More page: status text, progress, buttons. */
@Composable
fun UpdateBody(update: UpdateController, showLater: Boolean) {
    val ui by update.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val info = ui.info ?: return
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.upd_ready, info.version), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
        when {
            ui.phase == UpdatePhase.DOWNLOADING -> {
                LinearProgressIndicator(progress = { ui.progress }, Modifier.fillMaxWidth(), color = Jarvis.Accent)
                Text(stringResource(R.string.upd_downloading, (ui.progress * 100).toInt()), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            }
            ui.phase == UpdatePhase.INSTALLING ->
                Text(stringResource(R.string.upd_installing), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            else -> {
                if (ui.needsPermission) {
                    Text(
                        stringResource(R.string.upd_permission),
                        style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
                    )
                }
                ui.message?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill(stringResource(R.string.upd_install), strong = true) {
                        if (ui.needsPermission && !ApkInstaller.canInstall(ctx)) ctx.startActivity(ApkInstaller.permissionIntent(ctx))
                        else update.install()
                    }
                    if (showLater) Pill(stringResource(R.string.upd_later)) { update.later() }
                }
            }
        }
    }
}

/** More → Update: info plus the opt-in notification switch. */
@Composable
fun UpdateSection(update: UpdateController) {
    val ui by update.state.collectAsStateWithLifecycle()
    var notify by remember { mutableStateOf(update.notifyEnabled) }
    if (ui.info == null) Text(stringResource(R.string.upd_current), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
    else GlassCard(Modifier.fillMaxWidth()) { UpdateBody(update, showLater = false) }
    Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.upd_notify), color = Jarvis.Text)
            Text(stringResource(R.string.upd_notify_sub), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        Switch(checked = notify, onCheckedChange = { notify = it; update.notifyEnabled = it })
    }
    Pill(stringResource(R.string.upd_check)) { update.check(force = true) }
}

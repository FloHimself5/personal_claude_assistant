package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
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

/** Calm one-line banner on Today: "Update 0.x.y bereit · Installieren / Später". */
@Composable
fun UpdateBanner(update: UpdateController, modifier: Modifier = Modifier) {
    val ui by update.state.collectAsStateWithLifecycle()
    val info = ui.info
    if (info == null || (ui.snoozed && ui.phase == UpdatePhase.IDLE)) return
    GlassCard(modifier.fillMaxWidth(), border = Jarvis.Accent) {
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
        Text("Update ${info.version} bereit", style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
        when {
            ui.phase == UpdatePhase.DOWNLOADING -> {
                LinearProgressIndicator(progress = { ui.progress }, Modifier.fillMaxWidth(), color = Jarvis.Accent)
                Text("Wird geladen · ${(ui.progress * 100).toInt()} %", style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            }
            ui.phase == UpdatePhase.INSTALLING ->
                Text("Installation wird gestartet…", style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            else -> {
                if (ui.needsPermission) {
                    Text(
                        "Android muss Jarvis erlauben, Apps zu installieren. Aktiviere \"Aus dieser Quelle zulassen\" und komm zurück.",
                        style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
                    )
                }
                ui.message?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill("Installieren", strong = true) {
                        if (ui.needsPermission && !ApkInstaller.canInstall(ctx)) ctx.startActivity(ApkInstaller.permissionIntent(ctx))
                        else update.install()
                    }
                    if (showLater) Pill("Später") { update.later() }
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
    if (ui.info == null) Text("Die App ist aktuell.", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
    else GlassCard(Modifier.fillMaxWidth()) { UpdateBody(update, showLater = false) }
    Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text("Benachrichtigung bei neuem Update", color = Jarvis.Text)
            Text("Eine leise Meldung pro Version", style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        Switch(checked = notify, onCheckedChange = { notify = it; update.notifyEnabled = it })
    }
    Pill("Jetzt prüfen") { update.check(force = true) }
}

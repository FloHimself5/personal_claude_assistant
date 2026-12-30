package io.github.jarvis.companion.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.TextButton
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import com.google.zxing.BarcodeFormat
import com.journeyapps.barcodescanner.BarcodeEncoder
import kotlinx.coroutines.launch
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

/**
 * Small banner on the start page: version, "what's new" in one line, Update and Later. Tapping the text, a missing
 * permission or a failure opens More → App update ([details]), which has the room to explain.
 */
@Composable
fun UpdateBanner(update: UpdateController, modifier: Modifier = Modifier, details: () -> Unit) {
    val ui by update.state.collectAsStateWithLifecycle()
    val info = ui.info ?: return
    if (ui.hidden) return
    val busy = ui.phase == UpdatePhase.DOWNLOADING || ui.phase == UpdatePhase.INSTALLING
    var asked by remember { mutableStateOf(false) }
    LaunchedEffect(asked, ui.needsPermission, ui.phase) {
        if (asked && (ui.needsPermission || ui.phase == UpdatePhase.FAILED)) { asked = false; details() }
    }
    Row(
        modifier.clip(RoundedCornerShape(20.dp)).background(Jarvis.Panel).padding(start = 14.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f, fill = false).clickable(onClick = details).padding(vertical = 8.dp)) {
            Text(stringResource(R.string.upd_ready, info.version), style = MaterialTheme.typography.labelLarge, color = Jarvis.Text)
            val sub = if (busy) stringResource(R.string.upd_downloading, (ui.progress * 100).toInt()) else info.news(uiLanguage())
            sub?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        }
        if (!busy) {
            TextButton(onClick = { asked = true; update.install() }) { Text(stringResource(R.string.upd_install)) }
            TextButton(onClick = { update.later() }) { Text(stringResource(R.string.upd_later), color = Jarvis.TextMuted) }
        }
    }
}

@Composable
private fun uiLanguage(): String = LocalConfiguration.current.locales[0].language

/** More → App update: version, what's new, progress, buttons. */
@Composable
private fun UpdateBody(update: UpdateController) {
    val ui by update.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val info = ui.info ?: return
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { update.permissionChecked() }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.upd_ready, info.version), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
        info.news(uiLanguage())?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted) }
        when {
            ui.phase == UpdatePhase.DOWNLOADING -> {
                LinearProgressIndicator(progress = { ui.progress }, Modifier.fillMaxWidth(), color = Jarvis.Accent)
                Text(stringResource(R.string.upd_downloading, (ui.progress * 100).toInt()), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            }
            ui.phase == UpdatePhase.INSTALLING ->
                Text(stringResource(R.string.upd_installing), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            ui.needsPermission -> {
                Text(stringResource(R.string.upd_permission), style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text)
                Pill(stringResource(R.string.upd_open_settings), strong = true) { ctx.startActivity(ApkInstaller.permissionIntent(ctx)) }
            }
            else -> {
                ui.message?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                Pill(stringResource(R.string.upd_install), strong = true) { update.install() }
            }
        }
    }
}

/** A QR code that brings the app to a phone without it (one-time code, 10 minutes). */
@Composable
private fun OtherPhone(update: UpdateController) {
    val scope = rememberCoroutineScope()
    var link by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    Text(stringResource(R.string.upd_other_title), Modifier.padding(top = 16.dp), color = Jarvis.Text)
    Text(stringResource(R.string.upd_other_sub), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    link?.let { l ->
        val qr = remember(l) { BarcodeEncoder().encodeBitmap(l, BarcodeFormat.QR_CODE, 640, 640).asImageBitmap() }
        Image(qr, stringResource(R.string.upd_other_title), Modifier.padding(vertical = 8.dp).size(240.dp).clip(RoundedCornerShape(12.dp)))
    }
    if (failed) Text(stringResource(R.string.upd_other_failed), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
    Pill(stringResource(if (link == null) R.string.upd_other_show else R.string.upd_other_new), enabled = !busy) {
        busy = true
        scope.launch {
            try {
                link = update.linkForOtherPhone()
                failed = false
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                link = null
                failed = true
            } finally {
                busy = false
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
    else GlassCard(Modifier.fillMaxWidth()) { UpdateBody(update) }
    Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.upd_notify), color = Jarvis.Text)
            Text(stringResource(R.string.upd_notify_sub), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        Switch(checked = notify, onCheckedChange = { notify = it; update.notifyEnabled = it })
    }
    Pill(stringResource(R.string.upd_check)) { update.check(force = true) }
    OtherPhone(update)
}

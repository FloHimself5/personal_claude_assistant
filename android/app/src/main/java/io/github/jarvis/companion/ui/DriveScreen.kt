package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.clickable
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import android.Manifest
import android.content.pm.PackageManager
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.ChatRows
import io.github.jarvis.companion.voice.SpeechInput
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.jarvis.companion.R
import io.github.jarvis.companion.car.DriveAction
import io.github.jarvis.companion.car.DriveMode

/** Fullscreen big-button screen while the car is connected: Talk, Navigate home, Next appointment route, Read last message. */
@Composable
fun DriveScreen(vm: AppViewModel) {
    val close = { DriveMode.screen = false }
    val ctx = androidx.compose.ui.platform.LocalContext.current
    fun go(a: DriveAction) {
        val p = a.promptRes?.let { ctx.getString(it) } ?: a.prompt
        if (p == null) vm.launch(Launch.VOICE) else vm.send(p)
    val ctx = LocalContext.current
    val state by vm.state.collectAsStateWithLifecycle()
    var listening by remember { mutableStateOf(false) }
    var heard by remember { mutableStateOf("") }
    // "Talk" listens right here (the dialog covers the chat) and sends what was said; the reply shows below.
    val speech = remember {
        SpeechInput(
            ctx,
            onPartial = { heard = it },
            onResult = { t -> listening = false; heard = ""; if (t.isNotBlank()) vm.send(t) },
            onError = { m -> listening = false; heard = ""; Toast.makeText(ctx, m, Toast.LENGTH_SHORT).show() },
        )
    }
    DisposableEffect(Unit) { onDispose { speech.stop() } }
    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) { listening = true; speech.start() } else Toast.makeText(ctx, ctx.getString(R.string.ui_mic_needed), Toast.LENGTH_SHORT).show()
    }
    fun talk() {
        if (listening) { speech.stop(); listening = false; return }
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) { listening = true; speech.start() }
        else micPermission.launch(Manifest.permission.RECORD_AUDIO)
    }
    fun go(a: DriveAction) {
        val p = a.prompt
        if (p == null) talk() else vm.send(p)
    }
    val reply = state.messages.lastOrNull { !it.isUser && it.card == null && it.text.isNotBlank() && !ChatRows.hidden(it) }
    val sending = state.messages.lastOrNull()?.let { it.isUser && it.pending } == true
    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(Jarvis.BgBottom).statusBarsPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.drive_title), Modifier.weight(1f), style = MaterialTheme.typography.headlineMedium, color = Jarvis.Text)
                TextButton(onClick = close) { Text(stringResource(R.string.drive_close), color = Jarvis.TextMuted) }
            }
            val status = when {
                listening -> heard.ifBlank { stringResource(R.string.drive_listening) }
                sending -> stringResource(R.string.ui_sending)
                else -> reply?.text
            }
            if (status != null) {
                Text(status, Modifier.fillMaxWidth().glass(Jarvis.Card, border = Jarvis.Border, fill = Jarvis.Surface).padding(12.dp), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text, maxLines = 6)
            }
            listOf(
                DriveAction.TALK to R.string.drive_talk,
                DriveAction.NAVIGATE_HOME to R.string.drive_home,
                DriveAction.NEXT_ROUTE to R.string.drive_next,
                DriveAction.READ_LAST to R.string.drive_read,
            ).forEach { (a, label) ->
                Column(
                    Modifier
                        .fillMaxWidth()
                        .weight(1f)
                        .glass(Jarvis.Card, border = Jarvis.Border, fill = if (a == DriveAction.TALK) Jarvis.SurfaceStrong else Jarvis.Surface)
                        .clickable { go(a) }
                        .padding(16.dp),
                    verticalArrangement = Arrangement.Center,
                ) {
                    Text(stringResource(label), Modifier.fillMaxWidth(), style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text, textAlign = TextAlign.Center)
                }
            }
        }
    }
}

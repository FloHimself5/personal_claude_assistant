package io.github.jarvis.companion.capture

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.MonoLabel
import io.github.jarvis.companion.ui.Pill
import io.github.jarvis.companion.voice.SpeechInput
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * The one quick-capture sheet: text or voice, filed by the server's local rules ("→ shopping ✓ · Undo").
 * Opened from the quick-settings tile, the app shortcut, the "+" widget and the share sheet (text is saved at once).
 */
class CaptureActivity : ComponentActivity() {
    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(io.github.jarvis.companion.ui.AppLocale.wrap(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val shared = if (intent?.action == Intent.ACTION_SEND && intent.type?.startsWith("text/") == true) {
            CaptureLogic.fromShare(intent.getStringExtra(Intent.EXTRA_SUBJECT), intent.getStringExtra(Intent.EXTRA_TEXT))
        } else ""
        val voice = intent?.getBooleanExtra(EXTRA_VOICE, false) == true
        setContent { CompanionTheme { CaptureSheet(shared, voice, onClose = { finish() }) } }
    }

    companion object {
        const val EXTRA_VOICE = "voice"

        fun intent(ctx: Context, voice: Boolean = false) =
            Intent(ctx, CaptureActivity::class.java).putExtra(EXTRA_VOICE, voice)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
    }
}

@Composable
private fun CaptureSheet(shared: String, startVoice: Boolean, onClose: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var text by remember { mutableStateOf(shared) }
    var partial by remember { mutableStateOf("") }
    var listening by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf<CaptureResult?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var undone by remember { mutableStateOf(false) }

    fun save(line: String) {
        if (!CaptureLogic.sendable(line) || busy) return
        val api = Uploader.api(ctx)
        if (api == null) {
            error = "Not paired, open Jarvis first"
            return
        }
        busy = true
        error = null
        scope.launch {
            try {
                result = api.capture(line.trim())
            } catch (e: Exception) {
                error = "Could not save: ${e.message ?: e.javaClass.simpleName}"
            }
            busy = false
        }
    }

    val speech = remember {
        SpeechInput(
            ctx,
            onPartial = { partial = it },
            onResult = { t ->
                listening = false
                partial = ""
                if (t.isNotBlank()) { text = t; save(t) }
            },
            onError = { msg -> listening = false; partial = ""; error = msg },
        )
    }
    DisposableEffect(Unit) { onDispose { speech.stop() } }
    fun listen() { error = null; listening = true; speech.start() }
    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) listen() else error = "Microphone permission needed"
    }
    fun mic() {
        if (listening) { speech.stop(); listening = false; return }
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) listen()
        else micPermission.launch(Manifest.permission.RECORD_AUDIO)
    }

    LaunchedEffect(Unit) {
        if (shared.isNotBlank()) save(shared) else if (startVoice) mic()
    }
    // the confirmation closes itself unless the user is about to undo
    LaunchedEffect(result) {
        if (result != null) { delay(3500); onClose() }
    }

    Box(Modifier.fillMaxSize().background(Color(0x99000000)).clickable(onClick = onClose)) {
        Column(
            Modifier.align(Alignment.BottomCenter).fillMaxWidth().imePadding().navigationBarsPadding()
                .background(Jarvis.Panel, androidx.compose.foundation.shape.RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))
                .clickable(enabled = false) {}
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            val undoFailed = stringResource(R.string.cap_undo_failed)
            MonoLabel(stringResource(R.string.cap_title))
            val r = result
            if (r != null) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text(
                        if (undone) stringResource(R.string.cap_undone) else CaptureLogic.confirmation(r),
                        Modifier.weight(1f),
                        color = if (undone) Jarvis.TextMuted else Jarvis.Ok,
                    )
                    if (!undone && r.undoToken.isNotEmpty()) {
                        Pill(stringResource(R.string.cap_undo)) {
                            scope.launch {
                                runCatching { Uploader.api(ctx)?.undoCapture(r.undoToken) }
                                    .onSuccess { undone = true }
                                    .onFailure { error = undoFailed }
                            }
                        }
                    }
                }
            } else {
                OutlinedTextField(
                    value = if (listening && partial.isNotEmpty()) partial else text,
                    onValueChange = { text = it.take(CaptureLogic.MAX_CHARS) },
                    modifier = Modifier.fillMaxWidth(),
                    placeholder = { Text(if (listening) "Listening…" else "Milk, call Mum tomorrow 9, idea: …") },
                    minLines = 2,
                    maxLines = 5,
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { save(text) }),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                    Pill(if (listening) "■ Stop" else "🎙 Speak") { mic() }
                    Pill(if (busy) "Saving…" else "Save", strong = true, enabled = CaptureLogic.sendable(text) && !busy) { save(text) }
                }
            }
            error?.let { Text(it, color = Jarvis.Error, style = androidx.compose.material3.MaterialTheme.typography.bodySmall) }
        }
    }
}

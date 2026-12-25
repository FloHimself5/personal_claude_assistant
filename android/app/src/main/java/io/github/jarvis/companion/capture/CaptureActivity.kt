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
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.data.OfflineLogic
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
        show(intent)
    }

    /** A second share or tile tap while the sheet is still open: a fresh sheet for it (the first one keeps its text). */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        show(intent)
    }

    private var opened = 0

    private fun show(intent: Intent?) {
        val shared = if (intent?.action == Intent.ACTION_SEND && intent.type?.startsWith("text/") == true) {
            CaptureLogic.fromShare(intent.getStringExtra(Intent.EXTRA_SUBJECT), intent.getStringExtra(Intent.EXTRA_TEXT))
        } else ""
        val voice = intent?.getBooleanExtra(EXTRA_VOICE, false) == true
        val n = ++opened
        setContent { CompanionTheme { key(n) { CaptureSheet(shared, voice, onClose = { finish() }) } } }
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
    val draft = remember { CaptureDraft(ctx) }
    var text by rememberSaveable { mutableStateOf(shared.ifBlank { draft.text }) }
    /** One id per text: pressing Save again after a refusal replaces the queued line instead of adding a second one. */
    val id = rememberSaveable { OfflineLogic.newId() }
    var kept by rememberSaveable { mutableStateOf(false) } // the text is in the outbox
    var later by remember { mutableStateOf(false) }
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
            error = ctx.getString(R.string.cap_not_paired)
            return
        }
        busy = true
        error = null
        scope.launch {
            kept = true
            when (val r = CaptureOutbox.save(ctx, api, id, line)) {
                is CaptureOutbox.Outcome.Filed -> if (r.result != null) result = r.result else onClose()
                CaptureOutbox.Outcome.Later -> later = true
                is CaptureOutbox.Outcome.Refused -> error = ctx.getString(R.string.cap_refused, r.message)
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
                if (t.isNotBlank()) { text = CaptureLogic.mergeDraft(text, t); save(text) } // typed text stays
            },
            onError = { msg -> listening = false; partial = ""; error = msg },
        )
    }
    // closed without Save: what was typed (or heard so far) is there again next time
    val unsaved = rememberUpdatedState(if (kept) "" else if (listening) CaptureLogic.mergeDraft(text, partial) else text)
    fun keepDraft() {
        if (shared.isBlank()) draft.text = unsaved.value
        else if (unsaved.value.isNotBlank()) draft.text = CaptureLogic.mergeDraft(draft.text, unsaved.value)
    }
    if (shared.isBlank()) LaunchedEffect(unsaved.value) { delay(300); keepDraft() }
    DisposableEffect(Unit) { onDispose { speech.stop(); keepDraft() } }
    fun listen() { error = null; listening = true; speech.start() }
    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) listen() else error = ctx.getString(R.string.cap_mic_needed)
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
    LaunchedEffect(result, later) {
        if (result != null || later) { delay(3500); onClose() }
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
            if (later) {
                Text(stringResource(R.string.cap_later), color = Jarvis.Accent)
            } else if (r != null) {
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
                    onValueChange = { text = it.take(CaptureLogic.MAX_CHARS); kept = false },
                    modifier = Modifier.fillMaxWidth(),
                    placeholder = { Text(stringResource(if (listening) R.string.cap_listening else R.string.cap_hint)) },
                    minLines = 2,
                    maxLines = 5,
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { save(text) }),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                    Pill(stringResource(if (listening) R.string.cap_stop else R.string.cap_speak)) { mic() }
                    Pill(stringResource(if (busy) R.string.cap_saving else R.string.cap_save), strong = true, enabled = CaptureLogic.sendable(text) && !busy) { save(text) }
                }
            }
            error?.let { Text(it, color = Jarvis.Error, style = androidx.compose.material3.MaterialTheme.typography.bodySmall) }
        }
    }
}

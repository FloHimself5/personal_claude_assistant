package io.github.jarvis.companion.ui

import android.content.Intent
import android.net.Uri
import android.text.format.Formatter
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Card as MsgCard
import io.github.jarvis.companion.data.FileRef
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.notify.AppVisibility
import io.github.jarvis.companion.notify.Notifier
import androidx.lifecycle.compose.LifecycleResumeEffect
import android.Manifest
import android.content.pm.PackageManager
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.layout.size
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import io.github.jarvis.companion.R
import io.github.jarvis.companion.share.Staging
import io.github.jarvis.companion.voice.SpeechInput
import java.io.File

@Composable
fun ChatScreen(state: UiState, vm: AppViewModel, modifier: Modifier = Modifier) {
    var input by rememberSaveable { mutableStateOf("") }
    val list = rememberLazyListState()
    val last = state.messages.lastOrNull()

    val ctx = LocalContext.current
    // No notifications while the chat is on screen; clear the ones already shown.
    LifecycleResumeEffect(Unit) {
        AppVisibility.chatVisible = true
        Notifier.clearMessages(ctx)
        onPauseOrDispose { AppVisibility.chatVisible = false }
    }

    // Follow new messages and streaming edits, unless a notification asked for a specific message.
    LaunchedEffect(state.messages.size, last?.text, state.openMessageId) {
        val target = state.openMessageId
        if (target != null) {
            val i = state.messages.indexOfFirst { it.id == target }
            if (i >= 0) {
                list.scrollToItem(i + 1) // +1: the "load earlier" header item
                vm.messageOpened()
                return@LaunchedEffect
            } // not loaded yet: show the newest until it arrives
        }
        if (state.messages.isNotEmpty()) list.animateScrollToItem(state.messages.size)
    }

    Column(modifier.fillMaxSize().imePadding()) {
        if (!state.connected) LinearProgressIndicator(Modifier.fillMaxWidth())
        LazyColumn(
            state = list,
            modifier = Modifier.weight(1f).fillMaxWidth(),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            item {
                if (state.hasMore && state.messages.isNotEmpty()) {
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        TextButton(onClick = { vm.loadOlder() }) { Text("Load earlier messages") }
                    }
                }
            }
            items(state.messages, key = { it.id }) { MessageRow(it, vm) }
            if (state.typing) item { Text("Jarvis is working…", style = MaterialTheme.typography.labelMedium) }
        }
        state.upload?.let { p ->
            Text("Uploading… ${(p * 100).toInt()} %", style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(horizontal = 12.dp))
            LinearProgressIndicator(progress = { p }, modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp))
        }
        if (state.recording) RecordingBar(vm)
        Composer(state, vm, input, { input = it })
    }
}

/** Text field + attach menu + mic (tap: dictate into the field; hold: record a voice memo) + send. */
@Composable
private fun Composer(state: UiState, vm: AppViewModel, input: String, setInput: (String) -> Unit) {
    val ctx = LocalContext.current
    val focus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    var menu by remember { mutableStateOf(false) }
    var listening by remember { mutableStateOf(false) }
    var cameraFile by remember { mutableStateOf<File?>(null) }
    val currentInput by rememberUpdatedState(input)
    val speech = remember {
        SpeechInput(
            ctx,
            onPartial = { },
            onResult = { text -> listening = false; if (text.isNotBlank()) setInputAppend(currentInput, text, setInput) },
            onError = { msg -> listening = false; Toast.makeText(ctx, msg, Toast.LENGTH_SHORT).show() },
        )
    }
    DisposableEffect(Unit) { onDispose { speech.stop() } }

    val photos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(10)) { uris ->
        vm.attach(uris.map { it.toString() })
    }
    val documents = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        vm.attach(uris.map { it.toString() })
    }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val f = cameraFile
        if (ok && f != null) vm.attach(listOf(FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f).toString()), "image/jpeg")
        else f?.delete()
        cameraFile = null
    }
    fun takePhoto() {
        val f = File(Staging.dir(ctx), "photo-${System.currentTimeMillis()}.jpg")
        cameraFile = f
        camera.launch(FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f))
    }
    val cameraPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) takePhoto() else Toast.makeText(ctx, "Camera permission needed", Toast.LENGTH_SHORT).show()
    }
    var afterMicGrant by remember { mutableStateOf<(() -> Unit)?>(null) }
    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) afterMicGrant?.invoke() else Toast.makeText(ctx, "Microphone permission needed", Toast.LENGTH_SHORT).show()
        afterMicGrant = null
    }
    fun withMic(action: () -> Unit) {
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) action()
        else { afterMicGrant = action; micPermission.launch(Manifest.permission.RECORD_AUDIO) }
    }
    fun dictate() = withMic { listening = true; speech.start() }

    // shortcut / tile / widget requests
    LaunchedEffect(state.launch) {
        when (state.launch) {
            Launch.KEYBOARD -> { focus.requestFocus(); keyboard?.show() }
            Launch.VOICE -> dictate()
            Launch.MEMO -> withMic { vm.startMemo() }
            Launch.PHOTO -> photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            Launch.CHAT, null -> Unit
        }
        if (state.launch != null) vm.launched()
    }

    Row(Modifier.fillMaxWidth().padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
        Box {
            IconButton(onClick = { menu = true }) {
                Icon(painterResource(R.drawable.ic_attach), contentDescription = "Attach")
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                DropdownMenuItem(text = { Text("Photo or video") }, onClick = {
                    menu = false
                    photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo))
                })
                DropdownMenuItem(text = { Text("File") }, onClick = { menu = false; documents.launch(arrayOf("*/*")) })
                DropdownMenuItem(text = { Text("Take a photo") }, onClick = {
                    menu = false
                    if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) takePhoto()
                    else cameraPermission.launch(Manifest.permission.CAMERA)
                })
            }
        }
        OutlinedTextField(
            value = input,
            onValueChange = setInput,
            placeholder = { Text(if (listening) "Listening…" else "Message Jarvis") },
            modifier = Modifier.weight(1f).focusRequester(focus),
            maxLines = 5,
        )
        if (input.isBlank()) {
            MicButton(
                active = listening || state.recording,
                onTap = { if (listening) { speech.stop(); listening = false } else dictate() },
                onHoldStart = { withMic { vm.startMemo() } },
                onHoldEnd = { if (state.recording || vm.state.value.recording) vm.stopMemo(send = true) },
            )
        } else {
            IconButton(onClick = { vm.send(input); setInput("") }) {
                Icon(Icons.AutoMirrored.Filled.Send, contentDescription = "Send")
            }
        }
    }
}

private fun setInputAppend(current: String, text: String, set: (String) -> Unit) =
    set(if (current.isBlank()) text else current.trimEnd() + " " + text)

/** Tap → [onTap]; press and hold (≥ 400 ms) → [onHoldStart], release → [onHoldEnd]. */
@Composable
private fun MicButton(active: Boolean, onTap: () -> Unit, onHoldStart: () -> Unit, onHoldEnd: () -> Unit) {
    val tap by rememberUpdatedState(onTap)
    val start by rememberUpdatedState(onHoldStart)
    val end by rememberUpdatedState(onHoldEnd)
    val colors = MaterialTheme.colorScheme
    Box(
        Modifier
            .size(48.dp)
            .pointerInput(Unit) {
                awaitEachGesture {
                    awaitFirstDown()
                    val up = withTimeoutOrNull(400) { waitForUpOrCancellation() }
                    if (up != null) {
                        tap()
                    } else {
                        start()
                        waitForUpOrCancellation()
                        end()
                    }
                }
            }
            .semantics { contentDescription = "Voice: tap to dictate, hold to record a memo" },
        contentAlignment = Alignment.Center,
    ) {
        Icon(painterResource(R.drawable.ic_mic), contentDescription = null, tint = if (active) colors.error else colors.onSurfaceVariant)
    }
}

@Composable
private fun RecordingBar(vm: AppViewModel) {
    Surface(color = MaterialTheme.colorScheme.errorContainer, modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.padding(horizontal = 12.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("● Recording voice memo", modifier = Modifier.weight(1f), style = MaterialTheme.typography.labelLarge)
            TextButton(onClick = { vm.stopMemo(send = false) }) { Text("Cancel") }
            TextButton(onClick = { vm.stopMemo(send = true) }) { Text("Send") }
        }
    }
}

@Composable
private fun MessageRow(m: Message, vm: AppViewModel) {
    val colors = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth(), horizontalAlignment = if (m.isUser) Alignment.End else Alignment.Start) {
        val card = m.card
        if (card != null) {
            CardView(card, m, vm)
        } else {
            Surface(
                color = if (m.isUser) colors.primaryContainer else colors.surfaceVariant,
                shape = MaterialTheme.shapes.large,
                modifier = Modifier.widthIn(max = 340.dp),
            ) {
                Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
                    if (m.text.isNotEmpty()) MarkdownText(m.text)
                    m.files.forEach { FileLink(it, vm) }
                    if (m.pending) Text("sending…", style = MaterialTheme.typography.labelSmall)
                }
            }
        }
        if (m.actionsOpen && m.actions.isNotEmpty()) ButtonRow(m.actions, m, vm)
    }
}

@Composable
private fun MarkdownText(text: String) {
    val colors = MaterialTheme.colorScheme
    val annotated = remember(text, colors) { markdownToAnnotated(text, colors.primary, colors.surfaceContainerHighest) }
    SelectionContainer { Text(annotated, style = MaterialTheme.typography.bodyLarge) }
}

@Composable
private fun CardView(card: MsgCard, m: Message, vm: AppViewModel) {
    val colors = MaterialTheme.colorScheme
    val accent = when (card.accent) {
        "attention" -> Color(0xFFF9A825)
        "ok" -> Color(0xFF2E7D32)
        "error" -> colors.error
        else -> colors.outlineVariant
    }
    Card(
        border = BorderStroke(2.dp, accent),
        colors = CardDefaults.cardColors(containerColor = colors.surfaceContainer),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (card.title.isNotEmpty()) Text(card.title, style = MaterialTheme.typography.titleMedium)
            if (card.subtitle.isNotEmpty()) Text(card.subtitle, style = MaterialTheme.typography.bodySmall)
            card.sections.forEach { s ->
                if (s.heading.isNotEmpty()) Text(s.heading, fontWeight = FontWeight.SemiBold)
                s.lines.forEach { MarkdownText(it) }
            }
            m.files.forEach { FileLink(it, vm) }
            val buttons = card.buttons.filter { it.url.isNotEmpty() || m.actionsOpen }
            if (buttons.isNotEmpty()) ButtonRow(buttons, m, vm)
            if (card.footer.isNotEmpty()) Text(card.footer, style = MaterialTheme.typography.labelSmall)
        }
    }
}

@Composable
private fun ButtonRow(buttons: List<Button>, m: Message, vm: AppViewModel) {
    val ctx = LocalContext.current
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        buttons.forEach { b ->
            if (b.url.isNotEmpty()) {
                OutlinedButton(onClick = { openUrl(ctx, b.url) }) { Text(b.label) }
            } else {
                FilledTonalButton(onClick = { vm.tapAction(m, b.actionId.ifEmpty { b.label }) }) { Text(b.label) }
            }
        }
    }
}

@Composable
private fun FileLink(f: FileRef, vm: AppViewModel) {
    val ctx = LocalContext.current
    val label = "${f.name} (${Formatter.formatShortFileSize(ctx, f.size)})"
    if (f.url == null) {
        Text(label, style = MaterialTheme.typography.bodySmall)
    } else {
        TextButton(onClick = { vm.openFile(f.url, f.name) }) { Text(label) }
    }
}

private fun openUrl(ctx: android.content.Context, url: String) {
    try {
        ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
    } catch (_: android.content.ActivityNotFoundException) {
    }
}

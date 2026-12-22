package io.github.jarvis.companion.ui

import androidx.compose.ui.res.stringResource
import android.Manifest
import android.os.SystemClock
import android.os.Build
import android.view.HapticFeedbackConstants
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalView
import io.github.jarvis.companion.voice.PttAction
import io.github.jarvis.companion.voice.PttPhase
import io.github.jarvis.companion.voice.SpeechPlayer
import io.github.jarvis.companion.voice.PushToTalk
import kotlinx.coroutines.delay
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.text.format.Formatter
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.LifecycleResumeEffect
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.front.JarvisTalk
import io.github.jarvis.companion.ui.front.TalkOrb
import io.github.jarvis.companion.ui.front.orbStatus
import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Card as MsgCard
import io.github.jarvis.companion.data.CardRow
import io.github.jarvis.companion.data.ChatListLogic
import io.github.jarvis.companion.data.CardStat
import io.github.jarvis.companion.data.ChatActions
import io.github.jarvis.companion.data.ChatItem
import io.github.jarvis.companion.data.ChatRows
import io.github.jarvis.companion.data.FileRef
import io.github.jarvis.companion.data.Jobs
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.NowStrip
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.unit.Dp
import io.github.jarvis.companion.device.DeviceActionRunner
import io.github.jarvis.companion.notify.AppVisibility
import io.github.jarvis.companion.notify.Notifier
import io.github.jarvis.companion.share.Staging
import io.github.jarvis.companion.voice.SpeechInput
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import androidx.compose.runtime.rememberCoroutineScope
import java.io.File

/** Speech dictation (into the composer) and voice memos for the composer's mic; the orb is push-to-talk. */
@Stable
class VoiceControls {
    var listening by mutableStateOf(false)
    var partial by mutableStateOf("")
    /** Mic level 0..1 while dictating (the orb grows with it). */
    var level by mutableFloatStateOf(0f)
    internal var dictate: () -> Unit = {}
    internal var stopDictation: () -> Unit = {}
    internal var startMemo: () -> Unit = {}

    fun toggleDictation() = if (listening) stopDictation() else dictate()
}

@Composable
private fun rememberVoice(vm: AppViewModel, append: (String) -> Unit): VoiceControls {
    val ctx = LocalContext.current
    val voice = remember { VoiceControls() }
    val onText by rememberUpdatedState(append)
    val speech = remember {
        SpeechInput(
            ctx,
            onPartial = { voice.partial = it },
            onLevel = { voice.level = it },
            onResult = { text -> voice.listening = false; voice.partial = ""; if (text.isNotBlank()) onText(text) },
            onError = { msg -> voice.listening = false; voice.partial = ""; Toast.makeText(ctx, msg, Toast.LENGTH_SHORT).show() },
        )
    }
    DisposableEffect(Unit) { onDispose { speech.stop() } }
    var afterMicGrant by remember { mutableStateOf<(() -> Unit)?>(null) }
    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) io.github.jarvis.companion.widget.WidgetRefresh.all(ctx.applicationContext)
        if (granted) afterMicGrant?.invoke() else Toast.makeText(ctx, ctx.getString(R.string.ui_mic_needed), Toast.LENGTH_SHORT).show()
        afterMicGrant = null
    }
    fun withMic(action: () -> Unit) {
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) action()
        else { afterMicGrant = action; micPermission.launch(Manifest.permission.RECORD_AUDIO) }
    }
    voice.dictate = { withMic { voice.listening = true; speech.start() } }
    voice.stopDictation = { speech.stop(); voice.listening = false; voice.partial = "" }
    voice.startMemo = { withMic { vm.startMemo() } }
    return voice
}

/**
 * The Jarvis tab: greeting, orb, the "Now" strip and active agents on top, the
 * chat below. The orb shrinks while you scroll back through older messages and grows again at the newest.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ChatScreen(
    state: UiState,
    vm: AppViewModel,
    modifier: Modifier = Modifier,
    commands: CommandHost? = null,
    /** The new layout's way of talking (tap to talk, tap to send); null = the classic hold-to-talk orb. */
    talk: JarvisTalk? = null,
) {
    var input by rememberSaveable { mutableStateOf("") }
    val list = rememberLazyListState()
    OnTabRetap { list.animateScrollToItem(0) } // the top of the conversation; the next message scrolls down again
    val last = state.messages.lastOrNull()
    val rows = remember(state.messages) { ChatRows.collapse(state.messages) }
    val focus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    val voice = rememberVoice(vm) { text -> input = if (input.isBlank()) text else input.trimEnd() + " " + text }

    val ctx = LocalContext.current
    // No notifications while the chat is on screen; clear the ones already shown.
    LifecycleResumeEffect(Unit) {
        AppVisibility.chatVisible = true
        Notifier.clearMessages(ctx)
        onPauseOrDispose { AppVisibility.chatVisible = false }
    }

    // Whether the reader sits at the bottom; only changed when a scroll gesture ends (content growth must not flip it).
    var atBottom by remember { mutableStateOf(true) }
    LaunchedEffect(list) {
        snapshotFlow { list.isScrollInProgress }.collect { moving -> if (!moving) atBottom = !list.canScrollForward }
    }
    // Follow new messages and streaming edits, unless a notification asked for a specific message.
    LaunchedEffect(state.messages.size, last?.text, state.openMessageId) {
        val target = state.openMessageId
        if (target != null) {
            val i = ChatRows.indexOf(rows, target)
            if (i >= 0) {
                list.scrollToItem(i + 1) // +1: the "load earlier" header item
                vm.messageOpened()
                return@LaunchedEffect
            } // not loaded yet: show the newest until it arrives
        }
        // follow only when the reader is already at the bottom (or a message of their own was just added)
        if (rows.isNotEmpty() && (atBottom || last?.isUser == true)) {
            list.animateScrollToItem(rows.size)
            atBottom = true
        }
    }
    // Today rows / chips that prefill the composer.
    LaunchedEffect(state.draft) {
        state.draft?.let {
            input = it
            vm.draftUsed()
            focus.requestFocus()
            keyboard?.show()
        }
    }

    // Orb collapses when the user drags back into older messages; it grows again once the newest is reached.
    var readingOlder by remember { mutableStateOf(false) }
    // expand only when settled at the newest message: a drag/fling in progress can't flip it back (no size feedback loop)
    val expand by remember { derivedStateOf { NowStrip.expandOrb(readingOlder, !list.canScrollForward, list.isScrollInProgress) } }
    LaunchedEffect(expand) { if (expand) readingOlder = false }
    val dragThreshold = with(LocalDensity.current) { 48.dp.toPx() }
    val olderDrag = remember(dragThreshold) {
        object : NestedScrollConnection {
            var upward = 0f
            override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
                if (source == NestedScrollSource.UserInput) {
                    upward = if (available.y > 0f) upward + available.y else 0f
                    readingOlder = NowStrip.collapseOrb(readingOlder, upward, dragThreshold, list.canScrollBackward)
                }
                return Offset.Zero
            }
        }
    }
    val orbSize by animateDpAsState(
        NowStrip.orbSize(readingOlder).dp,
        if (LocalReducedMotion.current) snap() else spring(dampingRatio = 1f, stiffness = OrbMorph.STIFFNESS),
        label = "orbSize",
    )

    Column(modifier.fillMaxSize().imePadding()) {
        if (!state.connected) LinearProgressIndicator(Modifier.fillMaxWidth(), color = Jarvis.Accent, trackColor = Jarvis.BorderSoft)
        val ime = WindowInsets.isImeVisible
        AnimatedVisibility(
            visible = !ime,
            enter = fadeIn(tween(motionMs(220))) + expandVertically(tween(motionMs(220))),
            exit = fadeOut(tween(motionMs(160))) + shrinkVertically(tween(motionMs(160))),
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                GreetingLine(state, visible = !readingOlder)
                OrbHeader(state, vm, voice, orbSize, talk)
            }
        }
        var sheetId by rememberSaveable { mutableStateOf<String?>(null) }
        var sheetLast by remember { mutableStateOf<LiveJob?>(null) }
        val scope = rememberCoroutineScope()
        val inboxOn = state.status?.features?.get("inbox") == true
        val onNeedsYou: (LiveJob) -> Unit = { job ->
          if (inboxOn) vm.goTo(io.github.jarvis.companion.data.InboxLogic.jobLink(job.id)) else {
            // the job's open question/approval card in the chat, else the details sheet
            val i = state.messages.indexOfLast { m ->
                m.text.startsWith(Jobs.prefix(job)) && (m.actionsOpen || m.actions.isNotEmpty() || m.card?.buttons?.isNotEmpty() == true)
            }
            if (i >= 0) scope.launch { list.animateScrollToItem(i + 1) } else sheetId = job.id
          }
        }
        NowStripRow(state, vm, visible = !ime, onNeedsYou = onNeedsYou)
        // only running or waiting jobs; the strip is gone when nothing runs (finished jobs are listed on Today)
        AgentsStrip(state.jobs.filter { it.active }, onOpen = { sheetId = it.id }, onNeedsYou = onNeedsYou)
        sheetId?.let { id ->
            val job = state.jobs.firstOrNull { it.id == id }?.also { sheetLast = it } ?: sheetLast?.takeIf { it.id == id }
            if (job == null) sheetId = null
            else JobSheet(job, onCancel = { vm.cancelJob(id) }, onDismiss = { sheetId = null })
        }
        LazyColumn(
            state = list,
            modifier = Modifier.weight(1f).fillMaxWidth().nestedScroll(olderDrag),
            contentPadding = PaddingValues(horizontal = 14.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            item {
                if (state.hasMore && state.messages.isNotEmpty()) {
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        TextButton(onClick = { vm.loadOlder() }) { MonoLabel(stringResource(R.string.ui_load_earlier), color = Jarvis.Accent) }
                    }
                }
            }
            items(rows, key = { it.key }) { row ->
                when (row) {
                    is ChatItem.Single -> MessageRow(row.message, vm)
                    is ChatItem.JobRow -> JobProgressRow(row)
                }
            }
            if (state.typing) item { MonoLabel(stringResource(R.string.ui_jarvis_is_working), color = Jarvis.Accent) }
        }
        state.upload?.let { p ->
            MonoLabel(stringResource(R.string.ui_uploading, (p * 100).toInt()), Modifier.padding(horizontal = 14.dp))
            LinearProgressIndicator(
                progress = { p },
                modifier = Modifier.fillMaxWidth().padding(horizontal = 14.dp),
                color = Jarvis.Accent,
                trackColor = Jarvis.BorderSoft,
            )
        }
        if (state.recording) RecordingBar(vm)
        ChatActionRow(state, vm)
        OfflineChip(vm)
        FollowUpRow(state, vm)
        if (commands != null) SuggestionRow(commands, vm)
        Composer(state, vm, voice, input, { input = it }, focus, commands)
    }
}

/** "3 waiting to send" above the composer while the offline queue holds items; asks before sending items older than a day. */
@Composable
private fun OfflineChip(vm: AppViewModel) {
    val q by vm.offline.state.collectAsStateWithLifecycle()
    if (q.pending.isEmpty()) return
    MonoLabel(stringResource(R.string.offline_waiting, q.pending.size), Modifier.padding(horizontal = 14.dp, vertical = 4.dp), color = Jarvis.Accent)
    if (q.oldAsk > 0) {
        androidx.compose.material3.AlertDialog(
            onDismissRequest = {},
            title = { Text(stringResource(R.string.offline_old_title, q.oldAsk)) },
            text = { Text(stringResource(R.string.offline_old_body)) },
            confirmButton = { TextButton(onClick = { vm.offline.answerOld(true) }) { Text(stringResource(R.string.offline_old_send)) } },
            dismissButton = { TextButton(onClick = { vm.offline.answerOld(false) }) { Text(stringResource(R.string.offline_old_discard)) } },
        )
    }
}

/** "Good morning, Alex" above the orb (name from `/status`; without one just the greeting). */
@Composable
private fun GreetingLine(state: UiState, visible: Boolean) {
    val ctx = LocalContext.current
    var hour by remember { mutableIntStateOf(java.time.LocalTime.now().hour) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(60_000)
            hour = java.time.LocalTime.now().hour
        }
    }
    val text = remember(hour, state.status?.person, ctx) { NowStrip.greeting(hour, state.status?.person.orEmpty(), ctx.appStrings()) }
    AnimatedVisibility(
        visible = visible,
        enter = fadeIn(tween(motionMs(200))) + expandVertically(tween(motionMs(200))),
        exit = fadeOut(tween(motionMs(160))) + shrinkVertically(tween(motionMs(160))),
    ) {
        Text(
            text,
            Modifier.padding(top = 10.dp, start = 24.dp, end = 24.dp),
            style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
            color = Jarvis.Text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun OrbHeader(
    state: UiState,
    vm: AppViewModel,
    voice: VoiceControls,
    orbSize: Dp,
    talk: JarvisTalk? = null,
) {
    val ctx = LocalContext.current
    val view = LocalView.current
    val speaking by SpeechPlayer.playing.collectAsStateWithLifecycle()
    val inbox by vm.inbox.state.collectAsStateWithLifecycle()
    val agents = state.jobs.count { it.active }
    val mode = OrbLogic.resolve(
        OrbInput(
            cancelArmed = state.ptt == PttPhase.CANCEL_ARMED,
            recording = state.ptt == PttPhase.RECORDING || state.recording,
            listening = voice.listening,
            speaking = speaking != null,
            sending = state.sending > 0,
            typing = state.typing,
            connected = state.connected,
            needsYou = OrbLogic.needsYou(state.jobs.count { it.needsYou }, inbox.items.map { it.kind }),
            agents = agents,
        ),
    )
    // live timer + input level while the orb records
    var elapsed by remember { mutableLongStateOf(0L) }
    var level by remember { mutableFloatStateOf(0f) }
    val pttActive = state.ptt != PttPhase.IDLE
    LaunchedEffect(pttActive, state.pttStartedAt) {
        elapsed = 0L
        level = 0f
        while (pttActive) {
            elapsed = SystemClock.elapsedRealtime() - state.pttStartedAt
            level = 0.6f * level + 0.4f * vm.pttLevel()
            delay(80)
        }
    }
    LaunchedEffect(state.voiceHint) {
        if (state.voiceHint != null) {
            delay(2_500)
            vm.voiceHint(null)
        }
    }
    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) io.github.jarvis.companion.widget.WidgetRefresh.all(ctx.applicationContext)
        vm.voiceHint(ctx.getString(if (granted) R.string.ui_orb_hold else R.string.ui_mic_needed))
    }
    // light haptics: a reply arrives, needs-you appears (recording ticks only on the push-to-talk press-down)
    var lastMode by remember { mutableStateOf<OrbState?>(null) }
    LaunchedEffect(mode) {
        val before = lastMode
        lastMode = mode
        if (talk == null && before != null && OrbLogic.buzz(before, mode)) {
            view.performHapticFeedback(
                if (mode == OrbState.NEEDS_YOU && Build.VERSION.SDK_INT >= 30) HapticFeedbackConstants.CONFIRM else HapticFeedbackConstants.CLOCK_TICK,
            )
        }
    }
    val label = when (mode) {
        OrbState.RECORDING -> if (pttActive) stringResource(R.string.ui_orb_recording, PushToTalk.clock(elapsed)) else stringResource(R.string.ui_orb_memo)
        OrbState.CANCEL -> stringResource(R.string.ui_orb_release)
        OrbState.LISTENING -> voice.partial.ifBlank { stringResource(R.string.ui_orb_listening) }
        OrbState.SPEAKING -> stringResource(R.string.ui_orb_speaking)
        OrbState.THINKING -> state.voiceHint ?: stringResource(if (state.typing) R.string.ui_orb_working else R.string.ui_orb_sending)
        OrbState.NEEDS_YOU -> state.voiceHint ?: stringResource(R.string.ui_orb_needs_you)
        OrbState.TOOLS -> state.voiceHint ?: stringResource(R.string.ui_orb_agents, agents)
        OrbState.OFFLINE -> state.voiceHint ?: stringResource(R.string.ui_orb_offline)
        OrbState.IDLE -> state.voiceHint ?: stringResource(R.string.ui_orb_idle)
    }
    Column(Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 4.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        if (talk != null) TalkOrb(vm, talk, orbSize, mode = if (voice.listening) mode else talk.mode, level = if (voice.listening) voice.level else talk.level)
        else Orb(
            mode,
            diameter = orbSize,
            level = if (mode == OrbState.LISTENING) voice.level else level,
            agents = agents,
            onDown = {
                val granted = ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
                when (vm.pttDown(granted)) {
                    PttAction.RequestPermission -> { micPermission.launch(Manifest.permission.RECORD_AUDIO); false }
                    PttAction.Start -> { view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK); true } // the lightest tick, press-down only
                    else -> false
                }
            },
            onMove = { d, t -> if (vm.pttMove(d, t)) view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS) },
            onUp = { vm.pttUp() },
            onAbort = { vm.pttAbort() },
        )
        MonoLabel(
            if (talk != null && !voice.listening) orbStatus(talk) else label,
            Modifier.padding(horizontal = 24.dp),
            color = when (mode) {
                OrbState.RECORDING, OrbState.CANCEL -> Jarvis.Error
                OrbState.NEEDS_YOU -> Jarvis.Warn
                OrbState.IDLE -> if (state.voiceHint != null) Jarvis.Accent else Jarvis.TextMuted
                else -> Jarvis.Accent
            },
        )
        if (pttActive) {
            Box(Modifier.padding(top = 4.dp).width(96.dp).height(4.dp).background(Jarvis.BorderSoft, RoundedCornerShape(2.dp))) {
                Box(
                    Modifier.fillMaxHeight().fillMaxWidth(level.coerceIn(0.02f, 1f))
                        .background(if (mode == OrbState.CANCEL) Jarvis.TextMuted else Jarvis.Error, RoundedCornerShape(2.dp)),
                )
            }
        }
    }
}

/** Text field + attach menu + mic (tap: dictate into the field; hold: record a voice memo) + send. */
@Composable
private fun Composer(
    state: UiState,
    vm: AppViewModel,
    voice: VoiceControls,
    input: String,
    setInput: (String) -> Unit,
    focus: FocusRequester,
    commands: CommandHost?,
) {
    val ctx = LocalContext.current
    var sheet by remember { mutableStateOf(false) }
    val keyboard = LocalSoftwareKeyboardController.current
    val focusManager = LocalFocusManager.current
    var menu by remember { mutableStateOf(false) }
    var cameraFile by remember { mutableStateOf<File?>(null) }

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
        if (granted) takePhoto() else Toast.makeText(ctx, ctx.getString(R.string.ui_cam_needed), Toast.LENGTH_SHORT).show()
    }

    // shortcut / tile / widget requests
    LaunchedEffect(state.launch) {
        when (state.launch) {
            Launch.KEYBOARD -> { focus.requestFocus(); keyboard?.show() }
            // push-to-talk lives on the orb: close the keyboard so the orb shows, and say how it works
            Launch.VOICE -> { keyboard?.hide(); focusManager.clearFocus(); vm.voiceHint(ctx.getString(R.string.ui_orb_hold)) }
            Launch.MEMO -> voice.startMemo()
            Launch.PHOTO -> photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            Launch.CHAT, null -> Unit
        }
        if (state.launch != null) vm.launched()
    }

    Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        if (commands != null) {
            IconButton(onClick = { sheet = true }) {
                Text("⊞", color = Jarvis.TextMuted, style = MaterialTheme.typography.titleLarge, modifier = Modifier.semantics { contentDescription = ctx.getString(R.string.cmd_open) })
            }
            if (sheet) CommandSheet(commands) { sheet = false }
        }
        Box {
            IconButton(onClick = { menu = true }) {
                Icon(painterResource(R.drawable.ic_attach), contentDescription = stringResource(R.string.ui_attach), tint = Jarvis.TextMuted)
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                DropdownMenuItem(text = { Text(stringResource(R.string.ui_photo_or_video)) }, onClick = {
                    menu = false
                    photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo))
                })
                DropdownMenuItem(text = { Text(stringResource(R.string.ui_file)) }, onClick = { menu = false; documents.launch(arrayOf("*/*")) })
                DropdownMenuItem(text = { Text(stringResource(R.string.ui_take_a_photo)) }, onClick = {
                    menu = false
                    if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) takePhoto()
                    else cameraPermission.launch(Manifest.permission.CAMERA)
                })
            }
        }
        OutlinedTextField(
            value = input,
            onValueChange = setInput,
            placeholder = { Text(stringResource(if (voice.listening) R.string.ui_orb_listening else R.string.jt_message_hint), color = Jarvis.TextMuted) },
            modifier = Modifier.weight(1f).focusRequester(focus),
            maxLines = 5,
            shape = RoundedCornerShape(24.dp),
            colors = OutlinedTextFieldDefaults.colors(
                focusedContainerColor = Jarvis.Surface,
                unfocusedContainerColor = Jarvis.Surface,
                focusedBorderColor = Jarvis.Accent,
                unfocusedBorderColor = Jarvis.BorderSoft,
                cursorColor = Jarvis.Accent,
            ),
        )
        if (input.isBlank()) {
            MicButton(
                active = voice.listening || state.recording,
                onTap = { voice.toggleDictation() },
                onHoldStart = { voice.startMemo() },
                onHoldEnd = { if (vm.state.value.recording) vm.stopMemo(send = true) },
            )
        } else {
            IconButton(onClick = { vm.send(input); setInput("") }) {
                Icon(Icons.AutoMirrored.Filled.Send, contentDescription = stringResource(R.string.ui_send), tint = Jarvis.Accent)
            }
        }
    }
}

/** Tap → [onTap]; press and hold (≥ 400 ms) → [onHoldStart], release → [onHoldEnd]. */
@Composable
private fun MicButton(active: Boolean, onTap: () -> Unit, onHoldStart: () -> Unit, onHoldEnd: () -> Unit) {
    val micCd = stringResource(R.string.ui_cd_mic)
    val tap by rememberUpdatedState(onTap)
    val start by rememberUpdatedState(onHoldStart)
    val end by rememberUpdatedState(onHoldEnd)
    Box(
        Modifier
            .size(48.dp)
            .pointerInput(Unit) {
                awaitEachGesture {
                    awaitFirstDown()
                    var cancelled = false
                    val up = withTimeoutOrNull(400) { waitForUpOrCancellation().also { if (it == null) cancelled = true } }
                    when {
                        cancelled -> Unit // a parent (e.g. the tab pager) took the gesture: neither tap nor hold
                        up != null -> tap()
                        else -> {
                            start()
                            // Hold: keep the gesture (consume moves) so a sideways drift doesn't swipe tabs mid-memo.
                            do {
                                val ev = awaitPointerEvent()
                                ev.changes.forEach { it.consume() }
                            } while (ev.changes.any { it.pressed })
                            end()
                        }
                    }
                }
            }
            .semantics { contentDescription = micCd },
        contentAlignment = Alignment.Center,
    ) {
        Icon(painterResource(R.drawable.ic_mic), contentDescription = null, tint = if (active) Jarvis.Error else Jarvis.Accent)
    }
}

@Composable
private fun RecordingBar(vm: AppViewModel) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp).glass(border = Jarvis.Error).padding(horizontal = 12.dp, vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        MonoLabel(stringResource(R.string.ui_recording_voice_memo), Modifier.weight(1f), color = Jarvis.Error)
        TextButton(onClick = { vm.stopMemo(send = false) }) { Text(stringResource(R.string.cancel)) }
        TextButton(onClick = { vm.stopMemo(send = true) }) { Text(stringResource(R.string.ui_send)) }
    }
}

/** One row per sub-agent job: "● agent · state · 2:10", tap to see the earlier lines. */
@Composable
private fun JobProgressRow(row: ChatItem.JobRow) {
    var open by rememberSaveable(row.key) { mutableStateOf(false) }
    val tint = if (row.done) Jarvis.Ok else Jarvis.Accent
    Column(
        Modifier
            .fillMaxWidth()
            .background(tint.copy(alpha = 0.05f), AssistantShape)
            .drawBehind { drawRect(tint, size = Size(2.dp.toPx(), size.height)) }
            .clickable(enabled = row.lines.size > 1) { open = !open }
            .padding(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 8.dp),
    ) {
        val head = listOf(row.agent, row.state, if (row.elapsed > 0) Jobs.clock(row.elapsed.toLong()) else "")
            .filter { it.isNotBlank() }.joinToString(" · ")
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                (if (row.done) "✓ " else "● ") + head, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium,
                color = Jarvis.TextMuted, maxLines = if (open) 3 else 1, overflow = TextOverflow.Ellipsis,
            )
            if (row.lines.size > 1) Text(if (open) " ▴" else " ▾", style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)
        }
        if (open) row.lines.dropLast(1).asReversed().forEach {
            Text(it, Modifier.padding(top = 2.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
    }
}

private val AssistantShape = RoundedCornerShape(topEnd = 14.dp, bottomEnd = 14.dp)
private val UserShape = RoundedCornerShape(18.dp, 18.dp, 4.dp, 18.dp)

@Composable
internal fun MessageRow(m: Message, vm: AppViewModel) {
    var deleteMenu by remember { mutableStateOf(false) }
    Column(
        Modifier.fillMaxWidth().combinedClickable(onClick = {}, onLongClick = { deleteMenu = true }),
        horizontalAlignment = if (m.isUser) Alignment.End else Alignment.Start,
    ) {
        DropdownMenu(expanded = deleteMenu, onDismissRequest = { deleteMenu = false }) {
            DropdownMenuItem(text = { Text(stringResource(R.string.chat_delete_message)) }, onClick = { deleteMenu = false; vm.deleteMessage(m) })
        }
        val card = m.card
        when {
            card != null && card.isQuiet -> QuietLine(card, m)
            card != null && card.route != null -> RouteCardView(card, card.route)
            card != null && card.kind == "list" -> ListCardView(card, m, vm)
            card != null -> CardView(card, m, vm)
            m.isUser -> Column(
                Modifier
                    .widthIn(max = 300.dp)
                    .glass(UserShape, border = Jarvis.BorderSoft, fill = Color(0x10FFFFFF))
                    .padding(horizontal = 14.dp, vertical = 9.dp),
            ) { MessageBody(m, vm) }
            else -> Column(
                Modifier
                    .fillMaxWidth()
                    .background(Jarvis.Surface, AssistantShape)
                    .drawBehind { drawRect(Jarvis.Accent, size = Size(2.dp.toPx(), size.height)) }
                    .padding(start = 14.dp, end = 12.dp, top = 10.dp, bottom = 10.dp),
            ) { MessageBody(m, vm) }
        }
        if (m.actionsOpen && m.actions.isNotEmpty()) ButtonRow(m.actions, m, vm, Modifier.padding(top = 6.dp))
        if (!m.isUser && m.card == null && m.text.isNotBlank() && !m.pending && m.id.toLongOrNull() != null) RatingRow(m, vm)
    }
}

/** Small thumbs under a Jarvis reply; the weekly review reads the thumbs-down ones. */
@Composable
private fun RatingRow(m: Message, vm: AppViewModel) {
    val up = stringResource(R.string.chat_thumb_up)
    val down = stringResource(R.string.chat_thumb_down)
    val clipboard = androidx.compose.ui.platform.LocalClipboardManager.current
    Row(Modifier.padding(start = 10.dp, top = 2.dp), horizontalArrangement = Arrangement.spacedBy(2.dp), verticalAlignment = Alignment.CenterVertically) {
        MonoLabel(
            stringResource(R.string.chat_copy),
            Modifier.clickable { clipboard.setText(androidx.compose.ui.text.AnnotatedString(m.text)) }.padding(horizontal = 8.dp, vertical = 4.dp),
            color = Jarvis.Accent,
        )
        Text(
            "👍", Modifier.clickable { vm.rate(m, 1) }.padding(horizontal = 8.dp, vertical = 4.dp).semantics { contentDescription = up },
            style = MaterialTheme.typography.bodySmall, color = Jarvis.Text.copy(alpha = if (m.rating == 1) 1f else 0.35f),
        )
        Text(
            "👎", Modifier.clickable { vm.rate(m, -1) }.padding(horizontal = 8.dp, vertical = 4.dp).semantics { contentDescription = down },
            style = MaterialTheme.typography.bodySmall, color = Jarvis.Text.copy(alpha = if (m.rating == -1) 1f else 0.35f),
        )
    }
}

@Composable
private fun MessageBody(m: Message, vm: AppViewModel) {
    if (m.text.isNotEmpty()) MarkdownText(m.text)
    m.files.forEach { FileLink(it, vm) }
    m.audioUrl?.let { SpeakButton(m.id, vm.audioUrl(it)) }
    if (m.queued) MonoLabel(stringResource(R.string.offline_queued_label))
    else if (m.pending) MonoLabel(stringResource(R.string.ui_sending))
    else if (m.failed) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            MonoLabel(stringResource(R.string.chat_send_failed), color = MaterialTheme.colorScheme.error)
            Pill(stringResource(R.string.chat_send_retry), strong = true) { vm.retrySend(m) }
            Pill(stringResource(R.string.chat_send_discard)) { vm.discardFailed(m) }
        }
    }
}

/** Play / stop the spoken version of an assistant reply. */
@Composable
private fun SpeakButton(messageId: String, url: String) {
    val ctx = LocalContext.current
    val playing by SpeechPlayer.playing.collectAsStateWithLifecycle()
    val on = playing == messageId
    Pill(stringResource(if (on) R.string.jt_speak_stop else R.string.jt_speak_listen)) { SpeechPlayer.toggle(ctx, messageId, url) }
}

@Composable
internal fun MarkdownText(text: String) {
    val colors = MaterialTheme.colorScheme
    val annotated = remember(text, colors) { markdownToAnnotated(text, colors.primary, colors.surfaceContainerHighest) }
    SelectionContainer { Text(annotated, style = MaterialTheme.typography.bodyLarge, color = Jarvis.Text) }
}

@Composable
private fun CardView(card: MsgCard, m: Message, vm: AppViewModel) {
    val accent = when (card.accent) {
        "attention" -> Jarvis.Warn
        "ok" -> Jarvis.Ok
        "error" -> Jarvis.Error
        else -> Jarvis.Border
    }
    val report = card.kind == "report"
    GlassCard(Modifier.fillMaxWidth(), border = accent) {
        Column(verticalArrangement = Arrangement.spacedBy(if (report) 10.dp else 6.dp)) {
            if (card.header.isNotEmpty() || card.chip.isNotEmpty()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    MonoLabel(card.header, Modifier.weight(1f))
                    if (card.chip.isNotEmpty()) StatusChip(card.chip)
                }
            }
            if (card.title.isNotEmpty()) Text(card.title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            if (card.subtitle.isNotEmpty()) {
                if (report) MarkdownText(card.subtitle) else MonoLabel(card.subtitle)
            }
            if (card.stats.isNotEmpty()) StatTiles(card.stats)
            card.sections.forEach { s ->
                if (s.key.isNotEmpty() && s.collapsed) {  // brief2: collapsed section, long-press = less / notable / off
                    val prefs = vm.brief.state.collectAsStateWithLifecycle().value.hero?.prefs
                    BriefSectionView(
                        io.github.jarvis.companion.data.BriefSection(s.key, s.heading, s.lines, s.why),
                        prefs?.get(s.key),
                        onMode = { vm.brief.setMode(s.key, it) },
                        onOpened = { vm.brief.opened(s.key) },
                    )
                    return@forEach
                }
                if (s.heading.isNotEmpty()) Text(s.heading, fontWeight = FontWeight.SemiBold, color = accent.takeIf { it != Jarvis.Border } ?: Jarvis.Accent)
                s.lines.forEach { MarkdownText(it) }
            }
            if (card.rows.isNotEmpty()) DecisionRows(card.rows, m, vm)
            m.files.forEach { FileLink(it, vm) }
            val buttons = card.buttons.filter { it.url.isNotEmpty() || m.actionsOpen }
            if (buttons.isNotEmpty()) ButtonRow(buttons, m, vm, Modifier.padding(top = 4.dp))
            card.request?.let { ActionRunRow(it, m) }
            if (card.footer.isNotEmpty()) Text(card.footer, style = MaterialTheme.typography.labelSmall, color = Jarvis.TextMuted)
        }
    }
}

/** Device actions of an `action` card: runs on arrival when the app is open; the button covers confirm cards and late opens. */
@Composable
private fun ActionRunRow(req: io.github.jarvis.companion.device.ActionRequest, m: Message) {
    val ctx = LocalContext.current
    var done by remember(m.id) { mutableStateOf(DeviceActionRunner.isDone(ctx, m.id)) }
    val label = when {
        done -> stringResource(R.string.jt_action_sent)
        req.auto -> stringResource(R.string.jt_action_set_now)
        else -> req.confirmLabel
    }
    Pill(label) {
        if (!done) done = DeviceActionRunner.run(ctx, m.id, req.actions) || done
    }
}

/** Routine task result: one muted line with a green rule; tap opens the full report. */
@Composable
private fun QuietLine(card: MsgCard, m: Message) {
    val ctx = LocalContext.current
    val url = card.url.ifEmpty { card.buttons.firstOrNull { it.url.isNotEmpty() }?.url.orEmpty() }
    val quietCd = card.title + if (url.isNotEmpty()) stringResource(R.string.ui_cd_opens_report) else ""
    Row(
        Modifier
            .fillMaxWidth()
            .background(Jarvis.Ok.copy(alpha = 0.05f), AssistantShape)
            .drawBehind { drawRect(Jarvis.Ok, size = Size(2.dp.toPx(), size.height)) }
            .then(if (url.isNotEmpty()) Modifier.clickable { openUrl(ctx, url) } else Modifier)
            .padding(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 8.dp)
            .semantics { contentDescription = quietCd },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            card.title.ifEmpty { m.text },
            Modifier.weight(1f),
            style = MaterialTheme.typography.bodyMedium,
            color = Jarvis.TextMuted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        if (url.isNotEmpty()) Text(" ↗", style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)
    }
}

@Composable
private fun StatusChip(chip: String) {
    val color = when (chip) {
        "done" -> Jarvis.Ok
        "failed" -> Jarvis.Error
        else -> Jarvis.Warn
    }
    Box(
        Modifier
            .border(1.dp, color.copy(alpha = 0.45f), Jarvis.Pill)
            .padding(horizontal = 9.dp, vertical = 3.dp),
    ) { Text(chip, style = Jarvis.Label.copy(letterSpacing = 0.04.em), color = color, maxLines = 1) }
}

@Composable
private fun StatTiles(stats: List<CardStat>) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        stats.chunked(3).forEach { line ->
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                line.forEach { st ->
                    Column(
                        Modifier
                            .weight(1f)
                            .background(Jarvis.Surface, RoundedCornerShape(12.dp))
                            .padding(vertical = 8.dp, horizontal = 4.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Text(st.value, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text, maxLines = 1)
                        Text(
                            st.label.uppercase(),
                            style = Jarvis.Label.copy(fontSize = 10.sp, letterSpacing = 0.06.em),
                            color = Jarvis.TextMuted,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                repeat(3 - line.size) { Spacer(Modifier.weight(1f)) }
            }
        }
    }
}

/** Compact list card: rows under small headings, the first few shown, one Done per row (offline-safe via the todo outbox). */
@Composable
private fun ListCardView(card: MsgCard, m: Message, vm: AppViewModel) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    var ticked by rememberSaveable { mutableStateOf(setOf<String>()) }
    val rows = ChatListLogic.remaining(card.rows, ticked)
    val shown = ChatListLogic.visible(rows, card.collapsedAfter, expanded)
    GlassCard(Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (card.title.isNotEmpty()) Text(card.title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            if (card.subtitle.isNotEmpty()) Text(card.subtitle, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            var last = ""
            shown.forEach { r ->
                if (r.group.isNotEmpty() && r.group != last) MonoLabel(r.group)
                last = r.group
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(r.text, style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text)
                        if (r.meta.isNotEmpty()) Text(r.meta, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                    }
                    if (ChatListLogic.hasDone(r.action)) {
                        Pill(stringResource(R.string.chat_list_done), Modifier.defaultMinSize(minWidth = 48.dp, minHeight = 48.dp), strong = true) {
                            ChatListLogic.todoId(r.action)?.let { vm.toolSheets.tick(it) }
                            ChatListLogic.shopId(r.action)?.let { vm.kitchen.check(it) }
                            ticked = ticked + r.action
                        }
                    }
                }
            }
            val hidden = ChatListLogic.hiddenCount(rows, card.collapsedAfter)
            if (hidden > 0) {
                val label = if (expanded) stringResource(R.string.chat_list_show_less) else stringResource(R.string.chat_list_show_all, hidden)
                Pill(label) { expanded = ChatListLogic.toggled(expanded) }
            }
            if (card.buttons.isNotEmpty()) ButtonRow(card.buttons.filter { it.url.isNotEmpty() || m.actionsOpen }, m, vm)
        }
    }
}

/** One row per decision: text + meta, its buttons inline; answered (or closed) rows are greyed out. */
@Composable
private fun DecisionRows(rows: List<CardRow>, m: Message, vm: AppViewModel) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Box(Modifier.fillMaxWidth().height(1.dp).background(Jarvis.BorderSoft))
        rows.forEach { r ->
            val answered = r.done.isNotEmpty()
            val open = !answered && m.actionsOpen
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(
                    r.text,
                    style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.Medium),
                    color = if (answered) Jarvis.TextMuted else Jarvis.Text,
                )
                val meta = if (answered) r.done else r.meta
                if (meta.isNotEmpty()) {
                    Text(meta, style = MaterialTheme.typography.bodySmall, color = if (answered) Jarvis.Ok else Jarvis.TextMuted)
                }
                val buttons = r.buttons.filter { it.url.isNotEmpty() || open }
                if (buttons.isNotEmpty()) ButtonRow(buttons, m, vm)
            }
        }
    }
}

@Composable
private fun ButtonRow(buttons: List<Button>, m: Message, vm: AppViewModel, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    FlowRow(modifier, horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        buttons.forEach { b ->
            if (b.url.isNotEmpty()) {
                Pill(b.label + " ↗") { openUrl(ctx, b.url) }
            } else {
                Pill(b.label, strong = true) { vm.tapAction(m, b.actionId.ifEmpty { b.label }) }
            }
        }
    }
}

@Composable
private fun FileLink(f: FileRef, vm: AppViewModel) {
    val ctx = LocalContext.current
    val label = "${f.name} (${Formatter.formatShortFileSize(ctx, f.size)})"
    if (f.url == null) {
        Text(label, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    } else {
        Row(Modifier.padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Pill("📎 $label") { vm.openFile(f.url, f.name) }
            Spacer(Modifier.width(4.dp))
        }
    }
}

private fun openUrl(ctx: android.content.Context, url: String) = LinkOpener.open(ctx, url)

/** Stop while Jarvis works; otherwise Regenerate and quick-reply chips under the newest reply. */
@Composable
private fun ChatActionRow(state: UiState, vm: AppViewModel) {
    val chips = ChatActions.chipsFor(state.messages, state.typing)
    val regen = ChatActions.canRegenerate(state.messages, state.typing)
    if (!state.typing && !regen && chips == ChatActions.Chips.NONE) return
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (state.typing) {
            Pill(stringResource(R.string.chat_stop), strong = true, enabled = state.connected) { vm.stopTurn() }
            return@Row
        }
        val replies = when (chips) {
            ChatActions.Chips.YES_NO -> listOf(R.string.chat_chip_yes, R.string.chat_chip_no, R.string.chat_chip_more)
            ChatActions.Chips.FOLLOW_UP -> listOf(R.string.chat_chip_more, R.string.chat_chip_shorter, R.string.chat_chip_thanks)
            ChatActions.Chips.NONE -> emptyList()
        }
        // the chip text is what gets sent, in the app language
        replies.forEach { id -> val t = stringResource(id); Pill(t) { vm.send(t) } }
        if (regen) Pill(stringResource(R.string.chat_regenerate)) { vm.regenerate() }
    }
}

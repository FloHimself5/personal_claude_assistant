package io.github.jarvis.companion.widget

import android.Manifest
import android.app.Application
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.pointer.changedToUp
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.TokenStore
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.share.Staging
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.voice.PttAction
import io.github.jarvis.companion.voice.PttPhase
import io.github.jarvis.companion.voice.PushToTalk
import io.github.jarvis.companion.voice.VoiceRecorder
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import okhttp3.Response
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import org.json.JSONObject
import java.util.UUID

data class QuickAskState(
    val paired: Boolean = true,
    val sending: Boolean = false,
    val asked: Boolean = false,
    val working: Boolean = false,
    val reply: String = "",
    val error: String? = null,
    val ptt: PttPhase = PttPhase.IDLE,
    val pttStartedAt: Long = 0L,
    val hint: String? = null,
)

/**
 * Sends one message through the same API/session as the chat (so it shows up in the chat history) and streams the
 * answer from `/events`. Has its own connection; the chat screen is not involved.
 */
class QuickAskModel(app: Application) : AndroidViewModel(app) {
    private val store = TokenStore(app)
    private val api: Api? = store.token?.let { Api(store.baseUrl!!, it) }
    private val _state = MutableStateFlow(QuickAskState(paired = api != null))
    val state: StateFlow<QuickAskState> = _state

    private var source: EventSource? = null
    private var tracker: ReplyTracker? = null
    private val recorder = VoiceRecorder(app)
    private val ptt = PushToTalk()

    fun send(text: String) {
        val body = text.trim()
        if (body.isEmpty() || _state.value.sending) return
        ask { a, cid -> a.chat(body, cid) }
    }

    private fun ask(post: suspend (Api, String) -> io.github.jarvis.companion.data.Message) {
        val a = api ?: return
        _state.update { it.copy(sending = true, asked = true, reply = "", error = null, working = true) }
        viewModelScope.launch {
            try {
                // listen first, so nothing the answer streams in between is missed
                val (history, lastEvent) = a.messages(limit = 1)
                val t = ReplyTracker(history.maxOfOrNull { it.order } ?: 0L)
                tracker = t
                source?.cancel()
                source = a.events(lastEvent, listener(t))
                post(a, UUID.randomUUID().toString())
                _state.update { it.copy(sending = false) }
            } catch (e: Exception) {
                _state.update { it.copy(sending = false, working = false, error = e.message ?: e.toString()) }
            }
        }
    }

    private fun listener(t: ReplyTracker) = object : EventSourceListener() {
        override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
            val json = runCatching { JSONObject(data) }.getOrNull() ?: return
            when (type) {
                "message.created", "message.edited" -> if (t.accept(parseMessage(json))) _state.update { it.copy(reply = t.text) }
                "typing" -> _state.update { it.copy(working = json.optBoolean("active") || (it.reply.isEmpty() && it.asked)) }
            }
        }

        override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
            _state.update { it.copy(working = false) }
        }
    }

    // ---- push-to-talk: record a memo, the server transcribes it (same as the chat's orb) ----

    fun pttDown(permitted: Boolean): PttAction {
        val a = ptt.down(SystemClock.elapsedRealtime(), permitted)
        if (a == PttAction.Start) {
            try {
                recorder.start()
            } catch (e: Exception) {
                ptt.startFailed()
                _state.update { it.copy(error = "Can't record: ${e.message ?: e}") }
                return PttAction.None
            }
        }
        sync()
        return a
    }

    fun pttMove(distance: Float, threshold: Float) {
        if (ptt.move(distance, threshold)) sync()
    }

    fun pttUp() = finish(ptt.up(SystemClock.elapsedRealtime()))

    fun pttAbort() = finish(ptt.abort())

    private fun finish(a: PttAction) {
        when (a) {
            PttAction.Send -> {
                val f = recorder.stop()
                if (f == null) _state.update { it.copy(hint = PushToTalk.HINT) } else upload(f)
            }
            is PttAction.Discard -> {
                recorder.cancel()
                a.hint?.let { h -> _state.update { it.copy(hint = h) } }
            }
            else -> Unit
        }
        sync()
    }

    private fun upload(f: java.io.File) {
        val staged = listOf(Staging.local(f, f.name, "audio/mp4"))
        ask { a, cid ->
            try {
                a.upload(staged, "", cid)
            } finally {
                Staging.discard(staged)
            }
        }
    }

    private fun sync() = _state.update { it.copy(ptt = ptt.phase, pttStartedAt = ptt.startedAt, hint = if (ptt.active) null else it.hint) }

    fun clearHint() = _state.update { it.copy(hint = null) }

    override fun onCleared() {
        source?.cancel()
        ptt.abort()
        recorder.cancel()
    }
}

/** Transparent bottom sheet over the home screen: ask Jarvis by keyboard or hold-to-talk, see the answer, move on. */
class QuickAskActivity : ComponentActivity() {
    private val vm: QuickAskModel by viewModels()
    private var mode by mutableStateOf(QuickAskMode.TEXT)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        mode = QuickAskMode.fromAction(intent?.action)
        enableEdgeToEdge()
        setContent { CompanionTheme { QuickAskSheet(vm, mode, onClose = ::finish, onOpenChat = ::openChat) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        mode = QuickAskMode.fromAction(intent.action)
    }

    private fun openChat() {
        startActivity(
            Intent(this, MainActivity::class.java).setAction(MainActivity.ACTION_ASK)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        )
        finish()
    }
}

@Composable
private fun QuickAskSheet(vm: QuickAskModel, mode: QuickAskMode, onClose: () -> Unit, onOpenChat: () -> Unit) {
    val s by vm.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    var input by remember { mutableStateOf("") }
    val focus = remember { FocusRequester() }
    fun permitted() = ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    val micPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (!granted) android.widget.Toast.makeText(ctx, "Microphone permission needed", android.widget.Toast.LENGTH_SHORT).show()
    }
    LaunchedEffect(mode, s.paired) {
        if (s.paired && mode == QuickAskMode.TEXT) focus.requestFocus()
        if (s.paired && mode == QuickAskMode.VOICE && !permitted()) micPermission.launch(Manifest.permission.RECORD_AUDIO)
    }
    LaunchedEffect(s.hint) {
        if (s.hint != null) {
            delay(2_500)
            vm.clearHint()
        }
    }
    var elapsed by remember { mutableLongStateOf(0L) }
    LaunchedEffect(s.ptt, s.pttStartedAt) {
        while (s.ptt != PttPhase.IDLE) {
            elapsed = SystemClock.elapsedRealtime() - s.pttStartedAt
            delay(100)
        }
    }

    // scrim: tap outside the sheet dismisses
    Box(
        Modifier.fillMaxSize().background(androidx.compose.ui.graphics.Color(0x66000000))
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onClose),
        contentAlignment = Alignment.BottomCenter,
    ) {
        Column(
            Modifier.fillMaxWidth().imePadding().navigationBarsPadding().padding(12.dp)
                .clip(Jarvis.Card).background(Jarvis.Panel).border(1.dp, Jarvis.BorderSoft, Jarvis.Card)
                .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) {}
                .padding(16.dp).animateContentSize(),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (!s.paired) {
                Text("Pair this phone with Jarvis first (open the app).", color = Jarvis.Text, fontSize = 15.sp)
                Text("Open app", color = Jarvis.Accent, modifier = Modifier.clickable(onClick = onOpenChat))
                return@Column
            }
            if (s.asked) {
                Column(Modifier.heightIn(max = 280.dp).verticalScroll(rememberScrollState())) {
                    val shown = s.error?.let { "Error: $it" } ?: s.reply.ifEmpty { if (s.working) "Jarvis is thinking…" else "Waiting for an answer…" }
                    Text(shown, color = if (s.error != null) Jarvis.Error else Jarvis.Text, fontSize = 15.sp, overflow = TextOverflow.Clip)
                }
                Text("Open in chat", color = Jarvis.Accent, fontSize = 14.sp, modifier = Modifier.clickable(onClick = onOpenChat))
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                if (mode == QuickAskMode.VOICE) {
                    val label = when {
                        s.ptt == PttPhase.CANCEL_ARMED -> "Release to cancel"
                        s.ptt == PttPhase.RECORDING -> "Recording ${PushToTalk.clock(elapsed)} · slide away to cancel"
                        s.sending -> "Sending…"
                        else -> s.hint ?: "Hold the mic and speak"
                    }
                    Text(label, color = Jarvis.TextMuted, fontSize = 15.sp, modifier = Modifier.weight(1f), maxLines = 2)
                    HoldToTalk(vm, ::permitted) { micPermission.launch(Manifest.permission.RECORD_AUDIO) }
                } else {
                    BasicTextField(
                        value = input,
                        onValueChange = { input = it },
                        singleLine = true,
                        textStyle = androidx.compose.ui.text.TextStyle(color = Jarvis.Text, fontSize = 16.sp),
                        cursorBrush = SolidColor(Jarvis.Accent),
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                        keyboardActions = KeyboardActions(onSend = { vm.send(input); input = "" }),
                        modifier = Modifier.weight(1f).focusRequester(focus).clip(Jarvis.Pill).background(Jarvis.Surface)
                            .padding(horizontal = 16.dp, vertical = 12.dp),
                        decorationBox = { inner ->
                            if (input.isEmpty()) Text("Ask Jarvis…", color = Jarvis.TextMuted, fontSize = 16.sp)
                            inner()
                        },
                    )
                    Box(
                        Modifier.size(44.dp).clip(CircleShape).background(Jarvis.Accent).clickable(enabled = input.isNotBlank()) {
                            vm.send(input)
                            input = ""
                        },
                        contentAlignment = Alignment.Center,
                    ) { Text("➤", color = androidx.compose.ui.graphics.Color(0xFF04131C), fontSize = 18.sp) }
                }
            }
        }
    }
}

/** Hold to record, release to send, slide away to cancel (logic in [PushToTalk]). */
@Composable
private fun HoldToTalk(vm: QuickAskModel, permitted: () -> Boolean, askPermission: () -> Unit) {
    val s by vm.state.collectAsStateWithLifecycle()
    val recording = s.ptt != PttPhase.IDLE
    Box(
        Modifier.size(64.dp).clip(CircleShape)
            .background(Brush.radialGradient(listOf(if (recording) Jarvis.Warn else Jarvis.Accent, Jarvis.BgTop)))
            .pointerInput(Unit) {
                awaitEachGesture {
                    val down = awaitFirstDown(requireUnconsumed = false)
                    val act = vm.pttDown(permitted())
                    if (act == PttAction.RequestPermission) askPermission()
                    try {
                        while (true) {
                            val c = awaitPointerEventChange() ?: break
                            if (c.changedToUp()) {
                                vm.pttUp()
                                break
                            }
                            vm.pttMove((c.position - down.position).getDistance(), 120.dp.toPx())
                        }
                    } finally {
                        vm.pttAbort() // no-op once released
                    }
                }
            },
        contentAlignment = Alignment.Center,
    ) { Icon(painterResource(R.drawable.ic_mic), "Hold to talk", tint = androidx.compose.ui.graphics.Color(0xFF04131C), modifier = Modifier.size(28.dp)) }
}

private suspend fun androidx.compose.ui.input.pointer.AwaitPointerEventScope.awaitPointerEventChange() =
    awaitPointerEvent().changes.firstOrNull()

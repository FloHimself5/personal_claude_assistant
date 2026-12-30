package io.github.jarvis.companion.ui.front

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.SystemClock
import android.view.HapticFeedbackConstants
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.notify.AppVisibility
import io.github.jarvis.companion.ui.AppViewModel
import io.github.jarvis.companion.ui.OrbCanvas
import io.github.jarvis.companion.ui.OrbInput
import io.github.jarvis.companion.ui.OrbLogic
import io.github.jarvis.companion.ui.OrbState
import io.github.jarvis.companion.ui.UiState
import io.github.jarvis.companion.voice.PttAction
import io.github.jarvis.companion.voice.PttPhase
import io.github.jarvis.companion.voice.PushToTalk
import io.github.jarvis.companion.voice.SpeechPlayer
import kotlinx.coroutines.delay

/** What is open next to the orb: nothing, his answer, the text field, or the card of an open question. */
enum class TalkPanel { NONE, ANSWER, TYPE, CARD }

/**
 * Talking to Jarvis from wherever the user is: one object for the big orb on the front page and the small one at the
 * side. Recording and sending are the view model's push-to-talk and chat; this only keeps what is on screen.
 */
@Stable
class JarvisTalk(private val vm: AppViewModel) {
    var panel by mutableStateOf(TalkPanel.NONE)
    private var box by mutableStateOf(DraftBox())
    var draft: String
        get() = box.text
        internal set(v) { box = box.type(v) }

    /** When the last question was asked here; null = no question of this visit is on screen. */
    var asked by mutableStateOf<Asked?>(null)
        private set

    /** Questions of his the user has looked at: a tap on the orb talks again instead of showing the card. */
    var seen by mutableStateOf(emptySet<String>())
        private set

    // filled by [TalkEffects] on every composition
    var mode by mutableStateOf(OrbState.IDLE)
        internal set
    var questions by mutableStateOf(emptyList<InboxItem>())
        internal set
    var agents by mutableStateOf(0)
        internal set
    var level by mutableFloatStateOf(0f)
        internal set
    var elapsed by mutableLongStateOf(0L)
        internal set
    var micMissing by mutableStateOf(false)
        internal set
    internal var askMic: () -> Unit = {}
    internal var micGranted: () -> Boolean = { false }

    /** For the screen; the rules below ask [recording], which is never a frame late. */
    var listening by mutableStateOf(false)
        internal set
    val recording: Boolean get() = vm.state.value.ptt != PttPhase.IDLE
    val cardFirst: Boolean get() = TalkLogic.cardFirst(questions, seen) && panel != TalkPanel.CARD

    /** Counts the texts put into the box from outside, so an open box shows the new one. */
    var given by mutableIntStateOf(0)
        private set

    /** Starts listening; true when the microphone is on. */
    fun start(): Boolean {
        val a = vm.pttDown(micGranted())
        if (a == PttAction.RequestPermission) askMic()
        if (a == PttAction.Start) micMissing = false
        return a == PttAction.Start
    }

    /** Stops listening and sends what was said. */
    fun finish() {
        if (!recording) return
        mark()
        vm.pttUp()
    }

    fun cancel() = vm.pttAbort()

    /** A tap that is not a finger on the glass (TalkBack, a keyboard, a voice shortcut). */
    fun tap() {
        when {
            recording -> finish()
            cardFirst -> showCard()
            else -> start()
        }
    }

    /** Opens the text box with what was typed there and not sent; [text] is put behind it. */
    fun write(text: String? = null) {
        cancel()
        if (text != null) { box = box.offer(text); given++ }
        panel = TalkPanel.TYPE
    }

    fun send(text: String) {
        if (text.isBlank()) return
        mark()
        box = DraftBox()
        vm.send(text)
    }

    /** A page or a widget has just sent something in the user's name: show the answer here. False when nothing was sent. */
    fun follow(): Boolean {
        asked = TalkLogic.justSent(vm.state.value.messages, System.currentTimeMillis() / 1000.0) ?: return false
        panel = TalkPanel.ANSWER
        return true
    }

    private fun mark() {
        asked = TalkLogic.mark(vm.state.value.messages, System.currentTimeMillis() / 1000.0)
        panel = TalkPanel.ANSWER
    }

    fun showCard() {
        if (questions.isEmpty()) return
        seen = seen + questions.map { it.id }
        panel = TalkPanel.CARD
    }

    /** Closes what is open; the last answer is gone from the screen (it stays in the conversation). */
    fun close() {
        if (panel == TalkPanel.ANSWER) asked = null
        if (panel == TalkPanel.TYPE) box = box.closed()
        panel = TalkPanel.NONE
    }

    /** Another person uses the app now: nothing of the last one stays. */
    fun reset() {
        cancel()
        box = DraftBox()
        asked = null
        seen = emptySet()
        questions = emptyList()
        panel = TalkPanel.NONE
    }
}

@Composable
fun rememberJarvisTalk(vm: AppViewModel): JarvisTalk = remember(vm) { vm.talk ?: JarvisTalk(vm).also { vm.talk = it } }

/** Keeps [talk] up to date: orb state, open questions, level and time of a recording, the microphone permission. */
@Composable
fun TalkEffects(vm: AppViewModel, state: UiState, talk: JarvisTalk) {
    val ctx = LocalContext.current
    val view = LocalView.current
    val speaking by SpeechPlayer.playing.collectAsStateWithLifecycle()
    val inbox by vm.inbox.state.collectAsStateWithLifecycle()
    // the live link needs a moment at every start: grey only when it stays away
    var offline by remember { mutableStateOf(false) }
    LaunchedEffect(state.connected) { if (state.connected) offline = false else { delay(OFFLINE_GRACE_MS); offline = true } }
    val questions = TalkLogic.questions(inbox.items)
    val agents = state.jobs.count { it.active }
    val mode = OrbLogic.resolve(
        OrbInput(
            cancelArmed = state.ptt == PttPhase.CANCEL_ARMED,
            recording = state.ptt == PttPhase.RECORDING || state.recording,
            speaking = speaking != null,
            sending = state.sending > 0,
            typing = state.typing,
            connected = !offline,
            needsYou = questions.isNotEmpty(),
            agents = agents,
        ),
    )
    talk.questions = questions
    talk.agents = agents
    talk.mode = mode
    talk.listening = state.ptt != PttPhase.IDLE
    LaunchedEffect(questions.isEmpty()) { if (questions.isEmpty() && talk.panel == TalkPanel.CARD) talk.panel = TalkPanel.NONE }

    val active = state.ptt != PttPhase.IDLE
    LaunchedEffect(active, state.pttStartedAt) {
        talk.elapsed = 0L
        talk.level = 0f
        while (active) {
            talk.elapsed = SystemClock.elapsedRealtime() - state.pttStartedAt
            talk.level = 0.6f * talk.level + 0.4f * vm.pttLevel()
            if (talk.elapsed > OrbTouch.MAX_MS) talk.finish()
            delay(80)
        }
    }
    // a tapped recording has no finger on the glass that keeps the screen awake
    DisposableEffect(active) {
        view.keepScreenOn = active
        onDispose { view.keepScreenOn = false }
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        talk.micMissing = !granted
        if (granted) {
            io.github.jarvis.companion.widget.WidgetRefresh.all(ctx.applicationContext)
            talk.start()
        }
    }
    talk.askMic = { permission.launch(Manifest.permission.RECORD_AUDIO) }
    talk.micGranted = { ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED }

    var last by remember { mutableStateOf<OrbState?>(null) }
    LaunchedEffect(mode) {
        val before = last
        last = mode
        if (before != null && OrbLogic.buzz(before, mode)) view.performHapticFeedback(
            if (mode == OrbState.NEEDS_YOU && Build.VERSION.SDK_INT >= 30) HapticFeedbackConstants.CONFIRM else HapticFeedbackConstants.CLOCK_TICK,
        )
    }
    // his answer is on screen: no notification for it on top
    val watching = talk.asked != null && talk.panel == TalkPanel.ANSWER
    LifecycleResumeEffect(watching) {
        if (watching) AppVisibility.chatVisible = true
        onPauseOrDispose { if (watching) AppVisibility.chatVisible = false }
    }
}

private const val OFFLINE_GRACE_MS = 4_000L

/** The words that go with the orb's state (also what TalkBack reads as its state). */
@Composable
fun orbStatus(talk: JarvisTalk): String = when (talk.mode) {
    OrbState.RECORDING, OrbState.LISTENING -> stringResource(R.string.front_orb_listening, PushToTalk.clock(talk.elapsed))
    OrbState.CANCEL -> stringResource(R.string.front_orb_release)
    OrbState.THINKING -> stringResource(R.string.front_orb_moment)
    OrbState.SPEAKING -> stringResource(R.string.front_orb_speaking)
    OrbState.OFFLINE -> stringResource(R.string.front_orb_offline)
    OrbState.NEEDS_YOU -> questionText(talk.questions.size)
    OrbState.TOOLS -> stringResource(R.string.front_orb_agents)
    OrbState.IDLE -> stringResource(if (talk.micMissing) R.string.ui_mic_needed else R.string.front_orb_idle)
}

@Composable
fun questionText(n: Int): String = if (n == 1) stringResource(R.string.front_orb_question_one) else stringResource(R.string.front_orb_question_many, n)

/** The app's orb with [OrbTouch] on it: tap to talk, tap to send, or hold; the card of an unseen question comes first. */
@Composable
fun TalkOrb(vm: AppViewModel, talk: JarvisTalk, diameter: Dp, modifier: Modifier = Modifier, mode: OrbState = talk.mode, level: Float = talk.level) {
    val view = LocalView.current
    val label = stringResource(R.string.front_orb_cd)
    val status = orbStatus(talk)
    val action = stringResource(
        when {
            talk.listening -> R.string.front_orb_send
            talk.cardFirst -> R.string.front_orb_card
            else -> R.string.front_orb_start
        },
    )
    val write = stringResource(R.string.front_talk_write_cd)
    OrbCanvas(
        mode, level, agents = talk.agents, diameter = diameter,
        modifier = modifier
            .pointerInput(talk) {
                val far = 120.dp.toPx()
                val touch = OrbTouch()
                fun act(a: OrbAct) {
                    when (a) {
                        OrbAct.START -> if (talk.start()) view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                        OrbAct.SEND -> talk.finish()
                        OrbAct.CANCEL -> talk.cancel()
                        OrbAct.CARD -> talk.showCard()
                        OrbAct.NONE -> Unit
                    }
                }
                awaitEachGesture {
                    val first = awaitFirstDown(requireUnconsumed = false)
                    first.consume()
                    val second = talk.recording
                    act(touch.down(SystemClock.elapsedRealtime(), second, talk.cardFirst))
                    var away = false
                    var done = false
                    try {
                        while (true) {
                            val ev = withTimeoutOrNull(60) { awaitPointerEvent() }
                            if (ev == null) {
                                act(touch.held(SystemClock.elapsedRealtime()))
                                continue
                            }
                            val c = ev.changes.firstOrNull { it.id == first.id } ?: break
                            if (!c.pressed) {
                                c.consume()
                                done = true
                                act(touch.up(SystemClock.elapsedRealtime(), away, talk.elapsed))
                                break
                            }
                            if (c.isConsumed) break // a parent took over the gesture
                            val d = (c.position - first.position).getDistance()
                            away = d > far
                            if (!second && vm.pttMove(d, far)) view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
                            c.consume()
                        }
                    } finally {
                        if (!done && !second) talk.cancel()
                    }
                }
            }
            .onKeyEvent {
                if (it.type == KeyEventType.KeyUp && (it.key == Key.Enter || it.key == Key.DirectionCenter || it.key == Key.Spacebar)) { talk.tap(); true } else false
            }
            .focusable()
            .semantics {
                role = Role.Button
                contentDescription = label
                stateDescription = status
                onClick(action) { talk.tap(); true }
                customActions = listOf(CustomAccessibilityAction(write) { talk.write(); true })
            },
    )
}

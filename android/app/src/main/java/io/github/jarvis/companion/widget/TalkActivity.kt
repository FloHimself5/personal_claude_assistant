package io.github.jarvis.companion.widget

import android.Manifest
import android.app.Activity
import android.app.Application
import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewModelScope
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.device.DeviceActionRunner
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.notify.AppVisibility
import io.github.jarvis.companion.ui.AppLocale
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.ui.appStrings
import io.github.jarvis.companion.ui.openTailscale
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch

/** What the overlay keeps across a rotation: the turns of this visit. The round trip itself lives in [AskService]. */
class TalkModel(app: Application) : AndroidViewModel(app) {
    val state = MutableStateFlow(AskStore.load(app))
    val turns = MutableStateFlow<List<TalkTurn>>(emptyList())

    /** The inbox's open questions, while the sheet was opened for them. */
    val questions = QuestionDesk(app, viewModelScope)

    /** Raised to put the cursor into the text field. */
    var focusField by mutableIntStateOf(0)

    /** "Timer 10 min ✓": a device action of the answer that just ran on this phone. */
    var actionNote by mutableStateOf("")

    init {
        viewModelScope.launch {
            AskStore.live.filterNotNull().collect { written ->
                val next = written.tidied(System.currentTimeMillis())
                turns.value = TalkLogic.history(turns.value, state.value, next)
                if (next.phase == AskPhase.LISTENING || next.phase == AskPhase.SENDING) actionNote = ""
                state.value = next
            }
        }
    }
}

/**
 * "Talk to Jarvis" over the home screen: a translucent sheet in its own task, so the launcher stays visible behind it,
 * the app itself never opens and closing it lands on the home screen again. Opened from the widgets; it only draws
 * [AskStore] and starts [AskService], which talks in the same conversation as the app's chat.
 *
 * It is not shown over the lock screen (no `showWhenLocked`): a tap on a locked phone asks for the unlock first, and
 * locking the phone closes it.
 */
class TalkActivity : ComponentActivity() {
    private val vm: TalkModel by viewModels()

    /** How to open, handled once in [onResume]: the microphone may only be used while the activity is visible. */
    private var pendingMode: TalkMode? = null

    private val micPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) {
            WidgetRefresh.all(applicationContext)
            pendingMode = TalkMode.VOICE
            if (lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) consumeMode()
        } else {
            fail(AskError.NO_MIC)
        }
    }

    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(AppLocale.wrap(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val clear = android.graphics.Color.TRANSPARENT
        enableEdgeToEdge(SystemBarStyle.dark(clear), SystemBarStyle.dark(clear))
        if (savedInstanceState == null) pendingMode = modeOf(intent) // a rotation must not start a new recording
        setContent {
            CompanionTheme {
                val q by vm.questions.ui.collectAsState()
                if (!q.closed) {
                    QuestionSheet(
                        q,
                        onAnswer = { item, button, text ->
                            vm.questions.answer(item, button, text) { vm.actionNote = appStrings().get(R.string.question_answered) }
                        },
                        onNext = vm.questions::next,
                        onRetry = ::openQuestions,
                        onTalk = { open(TalkMode.VOICE) },
                        onOpenApp = { openApp(InboxLogic.link(q.item?.id.orEmpty())) },
                        onClose = ::finish,
                    )
                    return@CompanionTheme
                }
                TalkSheet(
                    vm,
                    onOrb = ::tapOrb,
                    onSay = ::say,
                    onChoose = ::choose,
                    onStop = { ask(AskService.ACTION_STOP_TURN) },
                    onFix = ::fix,
                    onOpenApp = { openApp() },
                    onClose = ::finish,
                )
            }
        }
        lifecycleScope.launch { repeatOnLifecycle(Lifecycle.State.STARTED) { runDeviceActions() } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        pendingMode = modeOf(intent)
    }

    override fun onStart() {
        super.onStart()
        AppVisibility.overlayVisible = true
        DeviceActionRunner.overlayShowing = true
    }

    override fun onResume() {
        super.onResume()
        consumeMode()
    }

    override fun onStop() {
        if (!isChangingConfigurations) {
            AppVisibility.overlayVisible = false
            DeviceActionRunner.overlayShowing = false
            // home, back, screen off, another app or an accepted call: nothing keeps listening or talking unseen
            if (AskService.active) ask(AskService.ACTION_CLOSE)
            if (!isFinishing) finish()
        }
        super.onStop()
    }

    private fun consumeMode() {
        val mode = pendingMode ?: return
        pendingMode = null
        open(mode)
    }

    private fun open(wanted: TalkMode) {
        val st = AskStore.load(this)
        // left behind by a killed process: nobody is working on it any more
        val orphan = st.busy && !AskService.active
        if (orphan) AskStore.write(this, AskState())
        val mode = if (orphan && wanted == TalkMode.SHOW) TalkMode.VOICE else wanted
        if (mode != TalkMode.QUESTION) vm.questions.close()
        when (TalkLogic.start(mode, Uploader.api(this) != null, AskService.micGranted(this), inCall())) {
            TalkStart.LISTEN -> if (orphan || st.phase != AskPhase.LISTENING) listen()
            TalkStart.ASK_PERMISSION -> micPermission.launch(Manifest.permission.RECORD_AUDIO)
            TalkStart.KEYBOARD -> {
                if (st.phase == AskPhase.ERROR) AskStore.write(this, AskState()) // an old error is no news
                vm.focusField++
            }
            TalkStart.SHOW -> Unit
            TalkStart.QUESTION -> openQuestions()
            TalkStart.UNPAIRED -> fail(AskError.NOT_PAIRED)
            TalkStart.IN_CALL -> fail(AskError.IN_CALL)
        }
    }

    private fun tapOrb(tap: OrbTap) {
        when (tap) {
            OrbTap.SEND -> ask(AskService.ACTION_STOP)
            OrbTap.LISTEN, OrbTap.INTERRUPT -> open(TalkMode.VOICE)
            OrbTap.NONE -> Unit
        }
    }

    private fun listen() {
        ContextCompat.startForegroundService(this, AskService.intent(this, AskService.ACTION_TOGGLE))
    }

    private fun say(text: String) {
        if (Uploader.api(this) == null) return fail(AskError.NOT_PAIRED)
        startService(AskService.intent(this, AskService.ACTION_SAY).putExtra(AskService.EXTRA_TEXT, text))
    }

    private fun choose(actionId: String) {
        val id = vm.state.value.choice?.messageId ?: return
        startService(
            AskService.intent(this, AskService.ACTION_CHOOSE)
                .putExtra(AskService.EXTRA_MESSAGE, id).putExtra(AskService.EXTRA_ACTION, actionId),
        )
    }

    private fun ask(action: String) {
        // refused once the app counts as in the background; a running service is still told directly while it is active
        runCatching { startService(AskService.intent(this, action)) }
    }

    private fun fix(f: TalkFix) {
        when (f) {
            TalkFix.OPEN_APP -> openApp()
            TalkFix.OPEN_VPN -> openTailscale(this)
            TalkFix.RESEND -> ask(AskService.ACTION_RESEND)
            TalkFix.LISTEN -> open(TalkMode.VOICE)
            TalkFix.ALLOW_MIC ->
                // after two refusals Android shows no dialog any more: the app's settings page is the only way
                if (shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)) {
                    micPermission.launch(Manifest.permission.RECORD_AUDIO)
                } else {
                    openSettings()
                }
        }
    }

    private fun openSettings() {
        runCatching { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null))) }
    }

    private fun openQuestions() = vm.questions.open { vm.actionNote = appStrings().get(R.string.question_none) }

    private fun openApp(page: String = "jarvis") {
        startActivity(goToTab(this, page))
        finish()
    }

    private fun fail(error: AskError) = AskStore.write(this, AskState().failed(error, System.currentTimeMillis()))

    private fun inCall() = TalkAudio.inCall(this)

    /** Timers, alarms and "open app" of the answer run from here: Android only lets a visible activity start them. */
    private suspend fun runDeviceActions() {
        while (true) {
            for ((id, actions) in DeviceActionRunner.takePending()) {
                val ok = DeviceActionRunner.run(this, id, actions) { startActivity(it) }
                vm.actionNote = actions.joinToString("\n") { it.summary } + if (ok) " ✓" else ""
            }
            delay(350)
        }
    }

    companion object {
        private const val EXTRA_MODE = "mode"

        fun intent(ctx: Context, mode: TalkMode): Intent = Intent(ctx, TalkActivity::class.java)
            .setAction("io.github.jarvis.companion.talk." + mode.name) // one PendingIntent per mode
            .putExtra(EXTRA_MODE, mode.name)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

        private fun modeOf(i: Intent?): TalkMode =
            TalkMode.entries.firstOrNull { it.name == i?.getStringExtra(EXTRA_MODE) } ?: TalkMode.VOICE
    }
}

/** The phone rings or a call (also a video call) is on: no recording, no talking. Needs no permission. */
internal object TalkAudio {
    fun inCall(ctx: Context): Boolean = ctx.getSystemService(AudioManager::class.java).mode.let {
        it == AudioManager.MODE_RINGTONE || it == AudioManager.MODE_IN_CALL || it == AudioManager.MODE_IN_COMMUNICATION
    }
}

/** The screen stays on while [on]: when it goes off the phone locks and the overlay closes. */
internal fun Activity.keepAwake(on: Boolean) {
    if (on) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
}

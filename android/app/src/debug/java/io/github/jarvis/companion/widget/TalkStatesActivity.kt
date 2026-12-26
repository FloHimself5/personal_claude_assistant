package io.github.jarvis.companion.widget

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.voice.SpeechPlayer
import kotlinx.coroutines.flow.MutableStateFlow

/**
 * Debug builds only: the talk overlay in one fixed state for pictures, without microphone, server or sound
 * (adb shell am start -n io.github.jarvis.companion/.widget.TalkStatesActivity --es state LISTENING).
 */
class TalkStatesActivity : ComponentActivity() {
    private val vm: TalkModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val clear = android.graphics.Color.TRANSPARENT
        enableEdgeToEdge(SystemBarStyle.dark(clear), SystemBarStyle.dark(clear))
        val now = System.currentTimeMillis()
        val question = "When should I leave for the design sync?"
        val answer = "Leave by 10:00. The drive to Studio Lindenhof takes 24 minutes, with 3 minutes of traffic."
        val state = when (intent.getStringExtra("state")) {
            "LISTENING" -> AskState(AskPhase.LISTENING, since = now)
            "THINKING" -> AskState(AskPhase.THINKING, transcript = question, since = now, lastEvent = now)
            else -> AskState(AskPhase.ANSWER, transcript = question, answer = answer, since = now, lastEvent = now)
        }
        AskStore.write(this, state)
        AskStore.level.value = if (state.phase == AskPhase.LISTENING) .5f else 0f
        speaking(intent.getStringExtra("state") == "SPEAKING")
        setContent { CompanionTheme { TalkSheet(vm, {}, {}, {}, {}, {}, {}, ::finish) } }
    }

    /** Pretends that an answer is read aloud (the player's own flow, so the app needs no hook for this). */
    private fun speaking(on: Boolean) {
        (SpeechPlayer.playing as MutableStateFlow<String?>).value = if (on) "preview" else null
    }

    override fun onStop() {
        super.onStop()
        speaking(false)
        AskStore.write(this, AskState())
        finish()
    }
}

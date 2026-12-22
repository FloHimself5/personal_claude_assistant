package io.github.jarvis.companion.assist

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.widget.AskPhase
import io.github.jarvis.companion.widget.AskState

/** What the assistant overlay shows for one [AskState] (pure, unit tested). */
data class OverlayModel(
    val headline: String,
    /** The transcript ("you said") while working, the streamed answer once there is one. */
    val body: String,
    val canSend: Boolean,
    val canAskAgain: Boolean,
    val listening: Boolean,
    val needsMic: Boolean = false,
)

object AssistLogic {
    fun overlay(st: AskState, now: Long, micGranted: Boolean, s: Strings): OverlayModel {
        if (!micGranted) {
            return OverlayModel(s.get(R.string.talk_problem), s.get(R.string.talk_err_mic), false, false, false, needsMic = true)
        }
        val answer = st.answer.ifBlank { st.transcript.takeIf { st.phase == AskPhase.THINKING }.orEmpty() }
        return when (st.phase) {
            AskPhase.IDLE -> OverlayModel(s.get(R.string.talk_starting), "", false, false, false)
            AskPhase.LISTENING -> OverlayModel(st.progress(now, s), st.transcript, true, false, true)
            AskPhase.SENDING, AskPhase.THINKING -> OverlayModel(st.progress(now, s), st.transcript, false, false, false)
            AskPhase.STREAMING -> OverlayModel(st.progress(now, s), answer, false, false, false)
            AskPhase.ANSWER -> OverlayModel("Jarvis", st.answer, false, true, false)
            AskPhase.ERROR -> OverlayModel("Jarvis", st.progress(now, s), false, true, false)
        }
    }

    /** Settings screens to try, best first, for "choose Jarvis as the digital assistant" (OEMs differ). */
    val DEFAULT_ASSISTANT_SETTINGS = listOf(
        "android.settings.VOICE_INPUT_SETTINGS", // stock Android: Default digital assistant app
        "android.settings.MANAGE_DEFAULT_APPS_SETTINGS", // Default apps list (Samsung: "Device assistance app" is in here)
        "android.settings.SETTINGS",
    )

    /** The explanation next to the Settings entry. */
    const val LIMITS = "Long-press power (or the assist gesture) opens Jarvis. On Samsung choose it under " +
        "\"Device assistance app\"; the side key may first need \"Wake Bixby\" set to double press."
}

/** Opens the system's default-assistant setting (the first screen the phone knows). */
object AssistSettings {
    /** True when Jarvis is the phone's digital assistant (the system's "assistant" setting names our package). */
    fun isDefault(ctx: android.content.Context): Boolean = runCatching {
        android.provider.Settings.Secure.getString(ctx.contentResolver, "assistant")?.contains(ctx.packageName) == true
    }.getOrDefault(false)

    fun open(ctx: android.content.Context) {
        for (action in AssistLogic.DEFAULT_ASSISTANT_SETTINGS) {
            try {
                ctx.startActivity(android.content.Intent(action).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
                return
            } catch (_: Exception) { // this OEM has no such screen: try the next
            }
        }
        android.widget.Toast.makeText(ctx, io.github.jarvis.companion.ui.AppLocale.wrap(ctx).getString(io.github.jarvis.companion.R.string.nf_assist_hint), android.widget.Toast.LENGTH_LONG).show()
    }
}

package io.github.jarvis.companion.widget

import io.github.jarvis.companion.data.Message

/** How the Quick Ask sheet opens: keyboard (tap on the bar) or hold-to-talk (tap on the mic). */
enum class QuickAskMode {
    TEXT, VOICE;

    companion object {
        const val ACTION_TEXT = "io.github.jarvis.companion.action.QUICK_ASK"
        const val ACTION_VOICE = "io.github.jarvis.companion.action.QUICK_ASK_VOICE"

        /** Unknown or missing actions open the keyboard. */
        fun fromAction(action: String?): QuickAskMode = if (action == ACTION_VOICE) VOICE else TEXT
    }
}

/**
 * Picks the reply to one question out of the chat event stream: only assistant messages newer than [baseline]
 * (the newest message id before sending) count; edits (streaming) replace the text of the same message.
 */
class ReplyTracker(private val baseline: Long) {
    private val parts = LinkedHashMap<String, String>()

    /** Feeds a created/edited message; returns true when the visible reply changed. */
    fun accept(m: Message): Boolean {
        if (m.isUser || m.order <= baseline) return false
        val text = display(m)
        if (text.isBlank() || parts[m.id] == text) return false
        parts[m.id] = text
        return true
    }

    /** All reply messages in arrival order, blank-line separated; empty until something arrived. */
    val text: String get() = parts.values.joinToString("\n\n")

    companion object {
        /** Message text, else the card title, else the file names. */
        fun display(m: Message): String =
            m.text.ifBlank { m.card?.title.orEmpty() }.ifBlank { m.files.joinToString(", ") { it.name } }
    }
}

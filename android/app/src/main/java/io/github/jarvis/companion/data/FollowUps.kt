package io.github.jarvis.companion.data

import io.github.jarvis.companion.R

/** Quick reply chips under Jarvis' last reply: a tap sends the localized text [textRes] as the user's next message. */
data class FollowUp(val id: String, val textRes: Int)

/** Local rules (no server call): a question gets Yes / No, a long answer Shorter, anything else a nudge to go on. */
object FollowUps {
    const val LONG_REPLY = 600

    fun select(last: Message?, typing: Boolean): List<FollowUp> {
        if (last == null || typing || last.isUser || last.pending || last.failed) return emptyList()
        if (last.card != null || last.actions.isNotEmpty() || last.text.isBlank() || last.id.toLongOrNull() == null) return emptyList()
        val text = last.text.trim()
        return when {
            isQuestion(text) -> listOf(FollowUp("yes", R.string.fu_yes), FollowUp("no", R.string.fu_no))
            text.length > LONG_REPLY -> listOf(FollowUp("shorter", R.string.fu_shorter), FollowUp("thanks", R.string.fu_thanks))
            else -> listOf(FollowUp("more", R.string.fu_more), FollowUp("thanks", R.string.fu_thanks))
        }
    }

    /** The reply ends in a question (a closing quote, bracket or emoji after the "?" still counts). */
    fun isQuestion(text: String): Boolean = text.trimEnd().takeLast(4).contains('?')
}

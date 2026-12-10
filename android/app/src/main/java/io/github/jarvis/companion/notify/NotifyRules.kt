package io.github.jarvis.companion.notify

import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Message

/** Pure decisions for message notifications (unit-tested). */
object NotifyRules {
    const val MESSAGES = "messages"
    const val ALERTS = "alerts"
    const val JOBS = "jobs"
    /** Importance of quiet lines: shown in the chat, never notified. */
    const val LOW = "low"
    private const val STREAMING_MARK = "▌"
    /** Edits of older messages (buttons closed etc.) never notify unless already shown. */
    const val EDIT_WINDOW_S = 600.0

    fun channelFor(importance: String): String = when (importance) {
        "alert" -> ALERTS
        "job" -> JOBS
        else -> MESSAGES
    }

    fun streaming(m: Message) = m.text.trimEnd().endsWith(STREAMING_MARK)

    /**
     * Whether an event should (re)post a notification. [shown] = this message already has one.
     * Created: notify unless still streaming. Edited: update a shown one; notify a recent message
     * whose stream just finished.
     */
    fun shouldPost(type: String, m: Message, shown: Boolean, nowS: Double): Boolean {
        if (m.isUser || m.role.isEmpty()) return false
        if (m.importance == LOW || m.card?.isQuiet == true) return false
        if (streaming(m)) return false
        return when (type) {
            "message.created" -> true
            "message.edited" -> shown || nowS - m.created < EDIT_WINDOW_S
            else -> false
        }
    }

    /** Up to [max] tappable buttons (no links), only while the message's buttons are open. */
    fun actionButtons(m: Message, max: Int = 2): List<Button> {
        if (!m.actionsOpen) return emptyList()
        val all = (m.card?.buttons.orEmpty() + m.actions).filter { it.url.isEmpty() && it.actionId.isNotEmpty() }
        return all.distinctBy { it.actionId }.take(max)
    }

    /** Plain-ish text for the notification body (markdown markers removed, streaming mark dropped). */
    fun bodyText(m: Message): String {
        val base = m.text.removeSuffix(STREAMING_MARK).trim()
        return base.replace(Regex("\\*\\*|__|`"), "").replace(Regex("\\[([^\\]]+)]\\([^)]+\\)"), "$1")
    }

    /** Stable notification id per message. */
    fun notificationId(messageId: String): Int = 10_000 + ((messageId.toLongOrNull() ?: messageId.hashCode().toLong()) % 1_000_000).toInt()
}

package io.github.jarvis.companion.data

/** Pure logic for the chat actions: regenerate, quick-reply chips (unit-tested). */
object ChatActions {
    /** Which chip set fits the newest Jarvis message. */
    enum class Chips { NONE, YES_NO, FOLLOW_UP }

    /** The text of the last message the user sent (not a failed one), or null. */
    fun lastUserText(messages: List<Message>): String? =
        messages.lastOrNull { it.isUser && !it.failed && it.text.isNotBlank() }?.text

    /** Regenerate needs a Jarvis text reply as the newest message, and nothing in flight. */
    fun canRegenerate(messages: List<Message>, typing: Boolean): Boolean {
        if (typing) return false
        val last = messages.lastOrNull() ?: return false
        return !last.isUser && last.card == null && last.text.isNotBlank() && lastUserText(messages) != null
    }

    /** Chips under the newest Jarvis text reply; none when it carries buttons or a card, or is still arriving. */
    fun chipsFor(messages: List<Message>, typing: Boolean): Chips {
        val last = messages.lastOrNull() ?: return Chips.NONE
        if (typing || last.isUser || last.pending || last.card != null) return Chips.NONE
        if (last.actionsOpen && last.actions.isNotEmpty()) return Chips.NONE
        val text = last.text.trim()
        if (text.isEmpty()) return Chips.NONE
        return if (text.endsWith("?")) Chips.YES_NO else Chips.FOLLOW_UP
    }
}

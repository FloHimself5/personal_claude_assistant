package io.github.jarvis.companion.data

/** What the chat list shows: a normal message, or one expandable row per sub-agent job (Q07). */
sealed interface ChatItem {
    val key: String

    data class Single(val message: Message) : ChatItem {
        override val key get() = message.id
    }

    /** All progress lines of one job: [state] is the latest, [lines] the history (oldest first). */
    data class JobRow(
        override val key: String,
        val agent: String,
        val state: String,
        val done: Boolean,
        val elapsed: Int,
        val lines: List<String>,
        /** Ids of the messages folded into this row (to find a message from a notification). */
        val messageIds: List<String>,
    ) : ChatItem
}

/** Pure list shaping for the chat (unit-tested). */
object ChatRows {
    /** Marks [id] as failed (no longer pending) so the text stays visible with a Retry. */
    fun markFailed(list: List<Message>, id: String): List<Message> =
        list.map { if (it.id == id) it.copy(pending = false, queued = false, failed = true) else it }

    /** Local messages that survive a reload from the server: still sending, or failed and waiting for Retry. */
    fun localKept(list: List<Message>): List<Message> = list.filter { it.pending || it.failed }

    private val LEGACY = Regex("^\\[([^·\\]]+?) · ([^\\]]+)]\\s*(.*)$", RegexOption.DOT_MATCHES_ALL)

    /** A leave-by update lives in the notification and on Today, not in the chat. */
    fun hidden(m: Message) = m.notice.live != null

    private data class Progress(val key: String, val agent: String, val state: String, val done: Boolean, val elapsed: Int, val line: String)

    private fun progressOf(m: Message): Progress? {
        m.notice.job?.takeIf { m.notice.kind == "progress" }?.let { j ->
            return Progress("job:${j.id}", j.agent, j.state, j.done, j.elapsed, listOf(j.agent, j.state).filter { it.isNotBlank() }.joinToString(": "))
        }
        // older servers: quiet "[agent · status] text" lines, one row per agent
        if (m.isUser || m.importance != "low" || m.card != null) return null
        val g = LEGACY.matchEntire(m.text.trim()) ?: return null
        val agent = g.groupValues[1].trim()
        val status = g.groupValues[2].trim()
        val text = g.groupValues[3].trim()
        return Progress("agent:$agent", agent, text.ifBlank { status }, status.equals("done", true), 0, text.ifBlank { status })
    }

    /** Messages -> chat items: progress lines of the same job fold into the row at the place of its first line. */
    fun collapse(messages: List<Message>): List<ChatItem> {
        val out = ArrayList<ChatItem>()
        val at = HashMap<String, Int>()
        for (m in messages) {
            if (hidden(m)) continue
            val p = progressOf(m)
            if (p == null) {
                out += ChatItem.Single(m)
                continue
            }
            val i = at[p.key]
            if (i == null) {
                at[p.key] = out.size
                out += ChatItem.JobRow(p.key, p.agent, p.state, p.done, p.elapsed, listOf(p.line), listOf(m.id))
            } else {
                val row = out[i] as ChatItem.JobRow
                val lines = if (row.lines.lastOrNull() == p.line) row.lines else row.lines + p.line
                out[i] = row.copy(state = p.state, done = p.done, elapsed = p.elapsed, lines = lines, messageIds = row.messageIds + m.id)
            }
        }
        return out
    }

    /** Index in [items] of the one that contains message [id], or -1. */
    fun indexOf(items: List<ChatItem>, id: String): Int = items.indexOfFirst {
        when (it) {
            is ChatItem.Single -> it.message.id == id
            is ChatItem.JobRow -> id in it.messageIds
        }
    }
}

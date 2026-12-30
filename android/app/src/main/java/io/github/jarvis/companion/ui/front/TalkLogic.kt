package io.github.jarvis.companion.ui.front

import io.github.jarvis.companion.data.ChatItem
import io.github.jarvis.companion.data.ChatRows
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.ui.OrbLogic

/** What the caller has to do after an [OrbTouch] event. */
enum class OrbAct { NONE, START, SEND, CANCEL, CARD }

/**
 * One finger on the orb, as plain rules: a tap starts listening and the next tap sends; holding records until the finger
 * lifts. While a question waits unseen ([down] with `cardFirst`) a tap shows it instead, holding still talks. Sliding away
 * before letting go cancels. Times in ms from any monotonic clock.
 */
class OrbTouch {
    private enum class Mode { IDLE, WAIT, FIRST, SECOND }

    private var mode = Mode.IDLE
    private var downAt = 0L

    /** [recording]: a tapped recording is running already. */
    fun down(now: Long, recording: Boolean, cardFirst: Boolean): OrbAct {
        downAt = now
        mode = when {
            recording -> Mode.SECOND
            cardFirst -> Mode.WAIT
            else -> Mode.FIRST
        }
        return if (mode == Mode.FIRST) OrbAct.START else OrbAct.NONE
    }

    /** The finger is still down: a hold on a waiting question becomes talking. */
    fun held(now: Long): OrbAct =
        if (mode == Mode.WAIT && now - downAt >= HOLD_MS) { mode = Mode.FIRST; downAt = now - TAP_MS; OrbAct.START } else OrbAct.NONE

    /** [away]: the finger left the orb; [recordedMs]: how long the recording has been running. */
    fun up(now: Long, away: Boolean, recordedMs: Long): OrbAct {
        val was = mode
        mode = Mode.IDLE
        return when (was) {
            Mode.IDLE -> OrbAct.NONE
            Mode.WAIT -> if (away) OrbAct.NONE else OrbAct.CARD
            Mode.FIRST -> when {
                away -> OrbAct.CANCEL
                now - downAt < TAP_MS -> OrbAct.NONE // a tap: keeps listening until the next one
                else -> OrbAct.SEND
            }
            Mode.SECOND -> if (away || recordedMs < TAP_MS) OrbAct.NONE else OrbAct.SEND // a bouncing double tap does not send
        }
    }

    companion object {
        /** Shorter than this is a tap (also the shortest recording that is sent). */
        const val TAP_MS = 600L
        const val HOLD_MS = 350L

        /** A forgotten recording is sent after this time. */
        const val MAX_MS = 120_000L
    }
}

enum class ExchangeState { SENDING, THINKING, OFFLINE, FAILED, ANSWERED }

/** When a question was asked: after the stored message [after], at [at] (epoch seconds). */
data class Asked(val after: Long, val at: Double)

/** The last question and his answer to it, taken from the one conversation. */
data class Exchange(val state: ExchangeState, val question: String?, val answer: Message?)

/**
 * The words in the text box. [offered] = what the box held right after a page or a widget put its words in: left untouched
 * these are not the user's words and go again, back to what was typed [before].
 */
data class DraftBox(val text: String = "", val before: String = "", val offered: String? = null) {
    private val untouched get() = offered != null && text == offered

    fun type(t: String) = copy(text = t)

    fun offer(words: String): DraftBox {
        val typed = if (untouched) before else text
        val all = TalkLogic.join(typed, words)
        return DraftBox(all, typed, all)
    }

    /** The box closes without sending. */
    fun closed() = DraftBox(if (untouched) before else text)
}

/** Pure rules of "Jarvis at your side" (unit tested). */
object TalkLogic {
    private const val JUST_SENT_S = 10
    /** Words put into the chat's text field by a page: behind what is typed there already, never instead of it. */
    fun join(typed: String, given: String): String = if (typed.isBlank() || typed == given) given else typed.trimEnd() + "\n" + given

    /** Back on the front page the card and the text box of a section close; [was]/[now]: in a section before and now. */
    fun closesOnReturn(was: Boolean, now: Boolean, panel: TalkPanel): Boolean = was && !now && (panel == TalkPanel.CARD || panel == TalkPanel.TYPE)

    /** Remembers the newest stored message; what comes later belongs to the question asked now. */
    fun mark(messages: List<Message>, nowSeconds: Double): Asked = Asked(messages.mapNotNull { it.id.toLongOrNull() }.maxOrNull() ?: 0L, nowSeconds)

    /** The question a page or a widget has just sent in the user's name (already stored or not); null when there is none. */
    fun justSent(messages: List<Message>, nowSeconds: Double): Asked? {
        val m = messages.lastOrNull { it.isUser }?.takeIf { kotlin.math.abs(nowSeconds - it.created) < JUST_SENT_S } ?: return null
        return m.id.toLongOrNull()?.let { Asked(it - 1, m.created) } ?: mark(messages, m.created)
    }

    /** What happened since [asked]. [sending]: a voice memo is on its way. Older unsent messages do not count. */
    fun exchange(messages: List<Message>, asked: Asked, sending: Boolean, connected: Boolean): Exchange {
        val since = messages.filter { if (it.id.toLongOrNull() == null) it.created >= asked.at - 1 else it.order > asked.after }
        val at = since.indexOfLast { it.isUser }
        val question = since.getOrNull(at)
        val answer = since.drop(at + 1).lastOrNull(::isAnswer)
        val state = when {
            question?.failed == true -> ExchangeState.FAILED
            answer != null && !sending -> ExchangeState.ANSWERED
            !connected || question?.queued == true -> ExchangeState.OFFLINE
            sending || question == null || question.pending -> ExchangeState.SENDING
            else -> ExchangeState.THINKING
        }
        return Exchange(state, question?.text?.takeIf { it.isNotBlank() }, answer.takeIf { state == ExchangeState.ANSWERED })
    }

    /** Something he says, as opposed to progress lines, quiet reports and leave-by updates. */
    fun isAnswer(m: Message): Boolean =
        !m.isUser && m.card?.isQuiet != true && (m.text.isNotBlank() || m.card != null || m.files.isNotEmpty()) &&
            ChatRows.collapse(listOf(m)).firstOrNull() is ChatItem.Single

    /** The inbox items that are open questions: they can be answered in place. */
    fun questions(items: List<InboxItem>): List<InboxItem> =
        items.filter { it.ask != false && (InboxLogic.inline(it) || it.kind in OrbLogic.NEEDS_KINDS) }

    /** A tap shows the card first while there is a question the user has not seen yet. */
    fun cardFirst(questions: List<InboxItem>, seen: Set<String>): Boolean = questions.any { it.id !in seen }

    /** An answer as one plain paragraph for his line on the front page (markdown marks dropped). */
    fun plain(m: Message): String {
        val raw = m.text.ifBlank { listOfNotNull(m.card?.title, m.card?.subtitle).filter { it.isNotBlank() }.joinToString(". ") }
        return raw.replace(Regex("```[\\s\\S]*?```"), " ").replace(Regex("\\[([^\\]]+)]\\([^)]+\\)"), "$1")
            .replace(Regex("(?m)^\\s*(#{1,6}|[-*•>]|\\d+\\.)\\s+"), "").replace(Regex("[*`]{1,3}(?=\\S)|(?<=\\S)[*`]{1,3}"), "")
            .replace(Regex("\\s+"), " ").trim()
    }

    /** Sections where the small orb stays away: the start page and the conversation have the big one. */
    fun sideOrb(place: String, front: String, jarvis: String): Boolean = place != front && place != jarvis
}

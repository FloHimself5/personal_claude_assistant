package io.github.jarvis.companion.notify

import io.github.jarvis.companion.data.Button
import io.github.jarvis.companion.data.Message

/** Pure decisions for message notifications (unit-tested). */
object NotifyRules {
    /** Android channels by tier (v2). */
    const val NOW = "act_now"
    const val FOR_YOU = "for_you"
    const val WHENEVER = "whenever"
    const val JOBS = "jobs"
    /** Channels of earlier versions, removed on upgrade. */
    val OLD_CHANNELS = listOf("messages", "alerts")
    val TIER_CHANNELS = listOf(NOW, FOR_YOU, WHENEVER)
    /** Importance of quiet lines: shown in the chat, never notified. */
    const val LOW = "low"
    private const val STREAMING_MARK = "▌"
    /** Edits of older messages (buttons closed etc.) never notify unless already shown. */
    const val EDIT_WINDOW_S = 600.0

    /** Channel by `notice.tier`; without a notice the old importance mapping (alert -> act now). */
    fun channelFor(m: Message): String = when (m.notice.tier) {
        "act_now" -> NOW
        "for_you" -> FOR_YOU
        "whenever" -> WHENEVER
        else -> when (m.importance) {
            "alert" -> NOW
            "job" -> JOBS
            else -> FOR_YOU
        }
    }

    /** Only time-critical and safety items show their content on the lock screen. */
    fun isPublic(m: Message): Boolean =
        channelFor(m) == NOW && m.notice.kind in setOf("time_critical", "safety")

    fun isProgress(m: Message) = m.notice.kind == "progress" && m.notice.job != null

    /** Title from the notice (never the app name); falls back to the card title, then the first text line. */
    fun titleOf(m: Message): String =
        m.notice.title.ifBlank { m.card?.title.orEmpty() }.ifBlank { bodyText(m).lineSequence().firstOrNull().orEmpty() }
            .ifBlank { "Neue Nachricht" }

    /** Notice body; a partner message ("conversation") carries its full text in the card subtitle, so the
     *  expanded notification shows all of it instead of the "From X:" prefixed line. */
    fun bodyOf(m: Message): String =
        m.notice.body.ifBlank {
            val sub = m.card?.subtitle.orEmpty().trim()
            if (m.notice.kind == "conversation" && sub.isNotEmpty()) sub else bodyText(m)
        }

    /** Where a tap goes. */
    sealed interface Route {
        data object Today : Route
        data object Learn : Route
        data object Money : Route
        data object MealPlan : Route
        data object Chat : Route
        data class Task(val id: String) : Route
    }

    fun routeOf(open: String): Route = when {
        open == "today" -> Route.Today
        open == "learn" -> Route.Learn
        open == "money" -> Route.Money
        open == "mealplan" -> Route.MealPlan
        open.startsWith("task:") && open.length > 5 -> Route.Task(open.removePrefix("task:"))
        else -> Route.Chat // chat, route (its card sits in the chat), empty, unknown
    }

    /** The app's `goTo` name for a route, or null = open the chat/message. */
    fun goToName(r: Route): String? = when (r) {
        Route.Today -> "today"
        Route.Learn -> "learn"
        Route.Money -> "money"
        Route.MealPlan -> "mealplan"
        else -> null // there is no task detail screen: tasks live in the chat
    }

    /** Layout of the notification and its buttons. */
    enum class Layout { APPROVAL, QUESTION, REMINDER, BRIEFING, QUIZ, RESULT, PLAIN }

    fun layoutOf(m: Message): Layout {
        val k = m.notice.kind
        val hasButtons = (m.card?.buttons.orEmpty() + m.actions).any { it.actionId.isNotEmpty() && it.url.isEmpty() }
        return when {
            k == "needs_you" && hasButtons -> Layout.APPROVAL
            k == "needs_you" -> Layout.QUESTION
            k == "time_critical" -> Layout.REMINDER
            k == "nudge" && m.notice.open == "learn" -> Layout.QUIZ
            k == "report" && m.notice.tier == "for_you" && m.notice.open == "today" -> Layout.BRIEFING
            k == "report" && m.notice.open.startsWith("task:") -> Layout.RESULT
            else -> Layout.PLAIN
        }
    }

    /** Sub-agent conversation (questions and results of a task): MessagingStyle with a Person per agent. */
    fun isAgentConversation(m: Message): Boolean =
        (layoutOf(m) == Layout.QUESTION || layoutOf(m) == Layout.RESULT) && m.notice.open.startsWith("task:")

    /** "Mail fragt" / "Mail möchte ..." / "Mail: 12 sorted" -> "Mail". */
    fun agentName(title: String): String {
        val t = title.trim()
        for (sep in listOf(" fragt", " möchte", " asks", " wants", ":")) {
            val i = t.indexOf(sep)
            if (i > 0) return t.substring(0, i).trim()
        }
        return t.ifBlank { "Agent" }
    }

    /** A button spec; [kind] decides local handling and styling. */
    data class Btn(val label: String, val actionId: String = "", val kind: BtnKind = BtnKind.ACTION)
    enum class BtnKind { ACTION, DENY, SNOOZE, TOMORROW, DONE, REPLY, PLAN, LISTEN, OPEN }

    const val SNOOZE_MINUTES = 30

    private fun serverButtons(m: Message): List<Button> =
        (m.card?.buttons.orEmpty() + m.actions).filter { it.url.isEmpty() && it.actionId.isNotEmpty() }.distinctBy { it.actionId }

    private val DENY = Regex("^(ablehnen|deny|reject|nein|no)$", RegexOption.IGNORE_CASE)

    /** The buttons of a notification by layout (no generic Reply chip anywhere). */
    fun buttonsFor(m: Message): List<Btn> {
        val server = serverButtons(m)
        return when (layoutOf(m)) {
            Layout.APPROVAL -> server.take(3).map { Btn(it.label, it.actionId, if (DENY.matches(it.label.trim()) || it === server.last() && server.size == 3) BtnKind.DENY else BtnKind.ACTION) }
            Layout.REMINDER -> listOf(
                Btn("Erledigt", server.firstOrNull()?.actionId.orEmpty(), BtnKind.DONE),
                Btn("Snooze 30 min", kind = BtnKind.SNOOZE),
                Btn("Morgen", kind = BtnKind.TOMORROW),
            )
            Layout.BRIEFING -> listOf(
                Btn("Tag planen", "say:Plan my day", BtnKind.PLAN),
                Btn("Anhören", kind = BtnKind.LISTEN),
                Btn("Öffnen", kind = BtnKind.OPEN),
            )
            Layout.QUIZ -> listOf(Btn("Antwort eingeben", kind = BtnKind.REPLY))
            Layout.QUESTION -> listOf(Btn("Antworten", kind = BtnKind.REPLY))
            Layout.RESULT, Layout.PLAIN -> if (m.actionsOpen) server.take(2).map { Btn(it.label, it.actionId) } else emptyList()
        }
    }

    /** Briefing body: the first three non-empty lines. */
    fun briefingLines(m: Message, n: Int = 3): String =
        bodyOf(m).lines().map { it.trim() }.filter { it.isNotEmpty() }.take(n).joinToString("\n")

    /** "Agent · state · 2:10" for the ongoing progress notification. */
    fun progressText(j: io.github.jarvis.companion.data.NoticeJob): String {
        val s = j.elapsed.coerceAtLeast(0)
        return listOf(j.agent, j.state, "%d:%02d".format(s / 60, s % 60)).filter { it.isNotBlank() }.joinToString(" · ")
    }

    fun notificationIdForJob(id: String): Int = 3_000_000 + (id.hashCode() and 0xFFFFF)

    fun summaryTitle(channel: String, n: Int): String = when (channel) {
        NOW -> "$n Meldungen"
        FOR_YOU -> "$n Nachrichten"
        else -> "$n Berichte"
    }

    /** Action ids of the quiz options (the server's option buttons answer by their label). */
    fun answerOptions(m: Message): List<String> = serverButtons(m).map { it.actionId }

    /** The option a typed answer means (ignoring case), else null. */
    fun matchOption(options: List<String>, typed: String): String? = options.firstOrNull { it.trim().equals(typed.trim(), ignoreCase = true) }

    /** Typed quiz answer -> matching button (case-insensitive), else null (send as chat). */
    fun matchAnswer(m: Message, typed: String): Button? =
        serverButtons(m).firstOrNull { it.label.trim().equals(typed.trim(), ignoreCase = true) }

    fun streaming(m: Message) = m.text.trimEnd().endsWith(STREAMING_MARK)

    /**
     * Whether an event should (re)post a notification. [shown] = this message already has one.
     * Created: notify unless still streaming. Edited: update a shown one; notify a recent message
     * whose stream just finished.
     */
    fun shouldPost(type: String, m: Message, shown: Boolean, nowS: Double): Boolean {
        if (m.isUser || m.role.isEmpty()) return false
        if (m.importance == LOW || m.card?.isQuiet == true) return false
        if (m.notice.kind == "progress") return false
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

    /** [text] without the cursor the server puts at the end while a reply is still streaming. */
    fun withoutMark(text: String): String = text.trimEnd().removeSuffix(STREAMING_MARK).trim()

    /** Plain-ish text for the notification body (markdown markers removed, streaming mark dropped). */
    fun bodyText(m: Message): String {
        val base = withoutMark(m.text)
        return base.replace(Regex("\\*\\*|__|`"), "").replace(Regex("\\[([^\\]]+)]\\([^)]+\\)"), "$1")
    }

    /** Stable notification id per message. */
    fun notificationId(messageId: String): Int = 10_000 + ((messageId.toLongOrNull() ?: messageId.hashCode().toLong()) % 1_000_000).toInt()
}

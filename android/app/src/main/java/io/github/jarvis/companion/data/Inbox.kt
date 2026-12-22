package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import org.json.JSONObject

/** One button of an inbox item: the same `POST /actions` call as the chat card's button ([messageId], [actionId]). */
data class InboxAction(val label: String, val actionId: String, val messageId: String)

/** One choice of an inline answer (`options` of an `approve_deny` or `options` answer). */
data class AnswerOption(val id: String, val label: String)

/** How an item is answered inline: [kind] is approve_deny, options, text or open (open = no inline answer, tap opens the source). */
data class InboxAnswer(
    val kind: String,
    val approveLabel: String = "",
    val denyLabel: String = "",
    val options: List<AnswerOption> = emptyList(),
)

/** One thing waiting for a decision (`GET /inbox`): [open] is where a tap on the title goes ("chat", "money", "task:<id>"). */
data class InboxItem(
    val id: String,
    val kind: String,
    val title: String,
    val body: String,
    val actions: List<InboxAction>,
    val open: String,
    /** "settle", "review" or "open": the label of the button that opens the item. */
    val openAction: String = "open",
    /** Epoch seconds a snoozed item comes back, null when it is not snoozed. */
    val until: Long? = null,
    /** `chat`, `jobs`, `autonomy` or a feature prefix; `high`, `normal` or `low`. */
    val source: String = "",
    val urgency: String = "normal",
    val created: Long? = null,
    /** Null on servers without inline answers (the old buttons then apply). */
    val answer: InboxAnswer? = null,
    /** True for a real ask, false for information ("Clear info" may dismiss it); null on older servers. */
    val ask: Boolean? = null,
)

/** The inbox as the server returns it: what waits ([count] = open items), and what is snoozed (hidden until `until`). */
data class InboxData(
    val items: List<InboxItem>,
    val snoozed: List<InboxItem>,
    val count: Int = items.size,
    /** How many items "Clear info" would dismiss; null on servers without `POST /inbox/clear` (the action is hidden). */
    val infoCount: Int? = null,
)

/** What a failed answer means for the user. */
enum class AnswerProblem { OFFLINE, ALREADY, EXPIRED, GONE, FAILED }

/** What a swipe or a menu entry does to an item. */
sealed class InboxChoice {
    data class Snooze(val whenValue: String) : InboxChoice()
    object PickDate : InboxChoice()
    object Dismiss : InboxChoice()
}

object InboxLogic {
    val presets = listOf("later_today", "tomorrow", "next_week")

    fun parseAll(o: JSONObject): InboxData {
        val items = parse(o)
        val info = if (o.has("info_count")) o.optInt("info_count") else null
        return InboxData(items, parse(o, "snoozed"), if (o.has("count")) o.optInt("count") else items.size, info)
    }

    /** "Clear info (n)" shows only when the server knows it ([infoCount] not null) and there is something to clear. */
    fun canClearInfo(infoCount: Int?): Boolean = infoCount != null && infoCount > 0

    /** Request body of `POST /inbox/clear`. */
    fun clearBody(): JSONObject = JSONObject().put("scope", "info")

    /** The ids a `POST /inbox/clear` answer dismissed. */
    fun clearedIds(o: JSONObject): List<String> =
        o.optJSONArray("ids")?.let { arr -> (0 until arr.length()).map { arr.optString(it) }.filter { it.isNotEmpty() } }.orEmpty()

    /** The list after a clear: the dismissed ids leave it at once (asks always stay). */
    fun withoutIds(items: List<InboxItem>, ids: Collection<String>): List<InboxItem> {
        val gone = ids.toSet()
        return items.filterNot { it.id in gone && it.ask != true }
    }

    /** Request body of `POST /inbox/<id>/answer`; [kind] is approve, deny, option or text. */
    fun answerBody(kind: String, clientId: String, optionId: String? = null, text: String? = null): JSONObject =
        JSONObject().put("kind", kind).put("client_id", clientId).apply {
            if (kind == "option" && optionId != null) put("option_id", optionId)
            if (kind == "text" && text != null) put("text", text.trim())
        }

    /** True when the item can be answered in the list (else it has the old buttons or just opens its target). */
    fun inline(item: InboxItem): Boolean = item.answer?.let { it.kind != "open" } == true

    /** A text answer may be sent when it has something in it. */
    fun canSendText(text: String): Boolean = text.isNotBlank() && text.length <= 2000

    /** What an error of the answer call means: 409 someone answered already, 410 the card expired, 404 gone, else offline or failed. */
    fun problem(e: Throwable): AnswerProblem = when {
        e is io.github.jarvis.companion.data.ApiException && e.code == 409 -> AnswerProblem.ALREADY
        e is io.github.jarvis.companion.data.ApiException && e.code == 410 -> AnswerProblem.EXPIRED
        e is io.github.jarvis.companion.data.ApiException && e.code == 404 -> AnswerProblem.GONE
        OfflineLogic.isOffline(e) -> AnswerProblem.OFFLINE
        else -> AnswerProblem.FAILED
    }

    /** Offline and failed answers keep the item in the list; the other problems mean it is no longer open. */
    fun keepsItem(p: AnswerProblem): Boolean = p == AnswerProblem.OFFLINE || p == AnswerProblem.FAILED

    /** The id an inbox link carries: `inbox:<id>` (a goTo name) gives `<id>`, a bare `inbox` gives "". Null when it is no inbox link. */
    fun linkId(name: String?): String? = when {
        name == null -> null
        name == "inbox" -> ""
        name.startsWith("inbox:") -> name.removePrefix("inbox:")
        else -> null
    }

    /** The goTo name that opens the inbox at a waiting sub-agent job. */
    fun jobLink(jobId: String): String = "inbox:job:$jobId"

    /** The goTo name for an item id ("" = the inbox itself). */
    fun link(inboxId: String): String = if (inboxId.isBlank()) "inbox" else "inbox:$inboxId"

    /** Index of the item to scroll to, -1 when it is not in the list. */
    fun indexOf(items: List<InboxItem>, id: String?): Int = if (id.isNullOrBlank()) -1 else items.indexOfFirst { it.id == id }

    fun parseAnswer(a: JSONObject?): InboxAnswer? {
        a ?: return null
        fun opts(key: String): List<AnswerOption> = a.optJSONArray(key)?.let { arr ->
            (0 until arr.length()).mapNotNull { i -> arr.optJSONObject(i)?.let { AnswerOption(it.optString("id"), it.optString("label")) }?.takeIf { o -> o.id.isNotEmpty() } }
        }.orEmpty()
        return InboxAnswer(a.optString("kind", "open"), a.optString("approve_label"), a.optString("deny_label"), opts("options"))
    }

    /** Swipe right dismisses, swipe left snoozes (until tomorrow; the long-press menu has the other times). */
    fun swipe(startToEnd: Boolean): InboxChoice = if (startToEnd) InboxChoice.Dismiss else InboxChoice.Snooze("tomorrow")

    /** The long-press menu: every snooze time, a date, dismiss. Every item kind gets the same entries. */
    fun menu(): List<InboxChoice> = presets.map { InboxChoice.Snooze(it) } + InboxChoice.PickDate + InboxChoice.Dismiss

    /** `YYYY-MM-DD` of a date picker value (UTC midnight millis), as the server's `when` takes it. */
    fun dateWhen(pickerMillis: Long): String =
        java.time.Instant.ofEpochMilli(pickerMillis).atZone(java.time.ZoneOffset.UTC).toLocalDate().toString()

    fun snoozeRes(whenValue: String): Int = when (whenValue) {
        "later_today" -> R.string.inbox_snooze_later
        "next_week" -> R.string.inbox_snooze_week
        else -> R.string.inbox_snooze_tomorrow
    }

    /** Label of the button that opens an item (a settle-up says "Settle now"). */
    fun openRes(openAction: String): Int = when (openAction) {
        "settle" -> R.string.inbox_settle_now
        "review" -> R.string.inbox_review
        else -> R.string.inbox_open
    }

    /** Restoring puts the item back: it leaves the snoozed list at once. */
    fun withoutSnoozed(items: List<InboxItem>, id: String): List<InboxItem> = items.filterNot { it.id == id }

    fun parse(o: JSONObject, key: String = "items"): List<InboxItem> {
        val arr = o.optJSONArray(key) ?: return emptyList()
        return (0 until arr.length()).mapNotNull { i ->
            val it = arr.optJSONObject(i) ?: return@mapNotNull null
            val acts = it.optJSONArray("actions")
            InboxItem(
                id = it.optString("id"),
                kind = it.optString("kind").ifEmpty { "other" },
                title = it.optString("title"),
                body = it.optString("body"),
                actions = (0 until (acts?.length() ?: 0)).mapNotNull { j ->
                    acts!!.optJSONObject(j)?.let { a -> InboxAction(a.optString("label"), a.optString("action_id"), a.optString("message_id")) }
                },
                open = it.optString("open"),
                openAction = it.optString("open_action").ifEmpty { "open" },
                until = if (it.has("until")) it.optDouble("until").toLong() else null,
                source = it.optString("source"),
                urgency = it.optString("urgency").ifEmpty { "normal" },
                created = if (it.has("created") && !it.isNull("created")) it.optDouble("created").toLong() else null,
                answer = parseAnswer(it.optJSONObject("answer")),
                ask = if (it.has("ask") && !it.isNull("ask")) it.optBoolean("ask") else null,
            )
        }.filter { it.id.isNotEmpty() }
    }

    /** Lines of the body on the card: what the user approves is shown in full, other texts are previews. */
    fun bodyLines(item: InboxItem): Int = if (item.answer?.kind == "approve_deny") Int.MAX_VALUE else 6

    /** Label of an item kind (string resource). */
    fun kindRes(kind: String): Int = when (kind) {
        "approval" -> R.string.inbox_kind_approval
        "question" -> R.string.inbox_kind_question
        "money" -> R.string.inbox_kind_money
        "invite" -> R.string.inbox_kind_invite
        "calendar" -> R.string.inbox_kind_calendar
        "nightshift" -> R.string.inbox_kind_nightshift
        "digest" -> R.string.inbox_kind_digest
        "recipe" -> R.string.inbox_kind_recipe
        "paperwork" -> R.string.inbox_kind_paperwork
        "mail" -> R.string.inbox_kind_mail
        else -> R.string.inbox_kind_other
    }

    /** The list without the answered [item] (it leaves the inbox at once; the next refresh confirms). */
    fun without(items: List<InboxItem>, item: InboxItem): List<InboxItem> = items.filterNot { it.id == item.id }

    /** Badge text on a tab: null for none, "9+" above nine. */
    fun badge(count: Int): String? = when {
        count <= 0 -> null
        count > 9 -> "9+"
        else -> count.toString()
    }

    /** Where a tap on an item goes: a route for a known page name or a chat/task target, else null (see EntryPoints.cardRoute). */
    fun target(open: String): String? = io.github.jarvis.companion.ui.EntryPoints.cardRoute(open)
}

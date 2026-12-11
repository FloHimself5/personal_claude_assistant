package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import org.json.JSONObject

/** One button of an inbox item: the same `POST /actions` call as the chat card's button ([messageId], [actionId]). */
data class InboxAction(val label: String, val actionId: String, val messageId: String)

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
)

/** The inbox as the server returns it: what waits, and what is snoozed (hidden until `until`). */
data class InboxData(val items: List<InboxItem>, val snoozed: List<InboxItem>)

/** What a swipe or a menu entry does to an item. */
sealed class InboxChoice {
    data class Snooze(val whenValue: String) : InboxChoice()
    object PickDate : InboxChoice()
    object Dismiss : InboxChoice()
}

object InboxLogic {
    val presets = listOf("later_today", "tomorrow", "next_week")

    fun parseAll(o: JSONObject): InboxData = InboxData(parse(o), parse(o, "snoozed"))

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
            )
        }.filter { it.id.isNotEmpty() }
    }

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

    /** Where a tap on an item goes: a section id for "money"/"chat"/"task:..." targets, else null. */
    fun target(open: String): String? = when {
        open == "money" -> "money"
        open == "recipes" -> "recipes"
        open == "paperwork" -> "paperwork"
        open == "post" -> "post"
        open == "chat" || open.startsWith("task:") -> "jarvis"
        else -> null
    }
}

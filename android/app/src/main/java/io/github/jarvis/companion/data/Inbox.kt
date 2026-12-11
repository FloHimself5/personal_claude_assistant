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
)

object InboxLogic {
    fun parse(o: JSONObject): List<InboxItem> {
        val arr = o.optJSONArray("items") ?: return emptyList()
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

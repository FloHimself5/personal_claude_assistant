package io.github.jarvis.companion.data

/** Pure rules of the compact chat list card (`kind == "list"`). */
object ChatListLogic {
    /** The rows to show: all when [expanded] or [collapsedAfter] is 0, else the first [collapsedAfter]. */
    fun visible(rows: List<CardRow>, collapsedAfter: Int, expanded: Boolean): List<CardRow> =
        if (expanded || collapsedAfter <= 0) rows else rows.take(collapsedAfter)

    fun hiddenCount(rows: List<CardRow>, collapsedAfter: Int): Int =
        if (collapsedAfter <= 0) 0 else (rows.size - collapsedAfter).coerceAtLeast(0)

    /** `todo.done:12` -> 12; any other action -> null. */
    fun todoId(action: String): Int? = idOf(action, "todo.done:")

    /** `shop.done:7` -> 7 (ticks a shopping entry off); any other action -> null. */
    fun shopId(action: String): Int? = idOf(action, "shop.done:")

    /** Only actions with an existing tool/outbox path get a Done button; unknown ones get none. */
    fun hasDone(action: String): Boolean = todoId(action) != null || shopId(action) != null

    /** The rows left after the ticked-off [done] actions. */
    fun remaining(rows: List<CardRow>, done: Set<String>): List<CardRow> = rows.filter { it.action !in done }

    /** The "show all" pill toggles. */
    fun toggled(expanded: Boolean): Boolean = !expanded

    private fun idOf(action: String, prefix: String): Int? =
        if (action.startsWith(prefix)) action.removePrefix(prefix).toIntOrNull() else null
}

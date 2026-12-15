package io.github.jarvis.companion.data

/** Pure rules of the compact chat list card (`kind == "list"`). */
object ChatListLogic {
    /** The rows to show: all when [expanded] or [collapsedAfter] is 0, else the first [collapsedAfter]. */
    fun visible(rows: List<CardRow>, collapsedAfter: Int, expanded: Boolean): List<CardRow> =
        if (expanded || collapsedAfter <= 0) rows else rows.take(collapsedAfter)

    fun hiddenCount(rows: List<CardRow>, collapsedAfter: Int): Int =
        if (collapsedAfter <= 0) 0 else (rows.size - collapsedAfter).coerceAtLeast(0)

    /** `todo.done:12` -> 12; any other action (not wired in the app yet) -> null. */
    fun todoId(action: String): Int? =
        if (action.startsWith("todo.done:")) action.removePrefix("todo.done:").toIntOrNull() else null
}

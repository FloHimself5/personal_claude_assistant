package io.github.jarvis.companion.widget

import org.json.JSONObject

data class NextUp(
    val title: String,
    val day: String,
    val time: String?,
    val allDay: Boolean,
    val location: String,
    val leaveBy: String?,
    val ride: String?,
    val delayMin: Int?,
    val cancelled: Boolean,
)

data class TodoItem(val text: String, val due: String?, val overdue: Boolean, val today: Boolean)

/** `GET /api/v1/widgets` (see docs/app-api.md). */
data class WidgetData(
    val nextUp: NextUp?,
    val todos: List<TodoItem>,
    val openTodos: Int,
    val overdue: Int,
    val todosAvailable: Boolean,
    val jobLine: String?,
)

private fun JSONObject.s(key: String): String? = if (isNull(key) || !has(key)) null else optString(key).ifEmpty { null }

fun parseWidgets(json: String): WidgetData {
    val o = JSONObject(json)
    val n = o.optJSONObject("next_up")
    val t = o.optJSONObject("todos")
    val items = t?.optJSONArray("items")
    return WidgetData(
        nextUp = n?.let {
            NextUp(
                title = it.s("title") ?: "Event",
                day = it.s("day") ?: "",
                time = it.s("time"),
                allDay = it.optBoolean("all_day"),
                location = it.s("location") ?: "",
                leaveBy = it.s("leave_by"),
                ride = it.s("ride"),
                delayMin = if (it.isNull("delay_min")) null else it.optInt("delay_min"),
                cancelled = it.optBoolean("cancelled"),
            )
        },
        todos = (0 until (items?.length() ?: 0)).mapNotNull { i ->
            items!!.optJSONObject(i)?.let { TodoItem(it.s("text") ?: "", it.s("due"), it.optBoolean("overdue"), it.optBoolean("today")) }
        },
        openTodos = t?.optInt("open") ?: 0,
        overdue = t?.optInt("overdue") ?: 0,
        todosAvailable = t != null,
        jobLine = o.optJSONObject("job_hunt")?.s("line"),
    )
}

/** Text shown in the widgets (pure, unit-tested). */
object WidgetFormat {
    fun nextTitle(n: NextUp?): String = n?.title ?: "Nothing coming up"

    /** "today 11:00 · Main St 1" / "tomorrow all day". */
    fun nextWhen(n: NextUp?): String {
        n ?: return "No appointments today or tomorrow"
        val time = if (n.allDay) "all day" else n.time.orEmpty()
        return listOf("${n.day} $time".trim(), n.location).filter { it.isNotEmpty() }.joinToString(" · ")
    }

    /** Leave-by line with ride and delay; null when there is no trip (no location, online, at home). */
    fun leaveLine(n: NextUp?): String? {
        n ?: return null
        if (n.cancelled) return "Connection cancelled, check alternatives"
        val leave = n.leaveBy ?: return null
        val ride = n.ride?.takeIf { it.isNotEmpty() }?.let { " · $it" }.orEmpty()
        val delay = n.delayMin?.takeIf { it > 0 }?.let { " · +$it min" }.orEmpty()
        return "Leave by $leave$ride$delay"
    }

    /** Whether the leave line should be highlighted (delay or cancellation). */
    fun leaveAlert(n: NextUp?): Boolean = n != null && (n.cancelled || (n.delayMin ?: 0) > 0)

    fun todosHeader(d: WidgetData?): String = when {
        d == null || !d.todosAvailable -> "Todos"
        d.openTodos == 0 -> "Todos · all done"
        d.overdue > 0 -> "Todos · ${d.openTodos} open, ${d.overdue} overdue"
        else -> "Todos · ${d.openTodos} open"
    }

    /** "• Call mum · today 18:00" / "! Tax return · 08.12." */
    fun todoLine(t: TodoItem): String {
        val bullet = if (t.overdue) "! " else "• "
        val due = t.due?.let { dueText(it, t.today) }?.let { " · $it" }.orEmpty()
        return bullet + t.text + due
    }

    /** "2026-12-10 18:00" (today) → "today 18:00"; "2026-12-08" → "08.12."; others unchanged. */
    fun dueText(due: String, today: Boolean): String {
        val m = Regex("""(\d{4})-(\d{2})-(\d{2})(?: (\d{2}:\d{2}))?""").matchEntire(due.trim()) ?: return due
        val (_, mo, d, time) = m.destructured
        val day = if (today) "today" else "$d.$mo."
        return if (time.isEmpty()) day else "$day $time"
    }

    fun jobLine(d: WidgetData?): String = d?.jobLine ?: "Job hunt: nothing new"

    /** "updated 5 min ago" (or the error when the last refresh failed). */
    fun updated(fetchedAt: Long, now: Long, error: String? = null): String {
        if (error != null && fetchedAt <= 0) return "offline · $error".take(60)
        if (fetchedAt <= 0) return "tap to refresh"
        val min = ((now - fetchedAt).coerceAtLeast(0) / 60_000).toInt()
        val age = when {
            min < 1 -> "updated just now"
            min < 60 -> "updated $min min ago"
            else -> "updated ${min / 60} h ago"
        }
        // the last good data stays on screen with its age; the failed refresh only adds "offline"
        return if (error != null) "$age · offline" else age
    }
}

package io.github.jarvis.companion.widget

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Strings
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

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
    fun nextTitle(n: NextUp?, s: Strings): String = n?.title ?: s.get(R.string.w_nothing_coming)

    /** "today 11:00 · Main St 1" / "tomorrow all day". */
    fun nextWhen(n: NextUp?, s: Strings): String {
        n ?: return s.get(R.string.w_no_appts_soon)
        val day = when (n.day) {
            "today" -> s.get(R.string.w_today)
            "tomorrow" -> s.get(R.string.w_tomorrow)
            else -> n.day
        }
        val time = if (n.allDay) s.get(R.string.w_all_day) else n.time.orEmpty()
        return listOf("$day $time".trim(), n.location).filter { it.isNotEmpty() }.joinToString(" · ")
    }

    /** Leave-by line with ride and delay; null when there is no trip (no location, online, at home). */
    fun leaveLine(n: NextUp?, s: Strings): String? {
        n ?: return null
        if (n.cancelled) return s.get(R.string.w_ride_cancelled)
        val leave = n.leaveBy ?: return null
        val delay = n.delayMin?.takeIf { it > 0 }?.let { s.get(R.string.w_commute_delay, it) }
        return listOfNotNull(s.get(R.string.w_leave_by, leave), n.ride?.takeIf { it.isNotEmpty() }, delay).joinToString(" · ")
    }

    /** Whether the leave line should be highlighted (delay or cancellation). */
    fun leaveAlert(n: NextUp?): Boolean = n != null && (n.cancelled || (n.delayMin ?: 0) > 0)

    fun todosHeader(d: WidgetData?, s: Strings): String = when {
        d == null || !d.todosAvailable -> s.get(R.string.w_todos)
        d.openTodos == 0 -> s.get(R.string.w_todos_done)
        d.overdue > 0 -> s.get(R.string.w_todos_overdue, d.openTodos, d.overdue)
        else -> s.get(R.string.w_todos_open, d.openTodos)
    }

    /** "• Call mum · today 18:00" / "! Tax return · 08.12." */
    fun todoLine(t: TodoItem, s: Strings): String {
        val bullet = if (t.overdue) "! " else "• "
        val due = t.due?.let { dueText(it, t.today, s) }?.let { " · $it" }.orEmpty()
        return bullet + t.text + due
    }

    /** "2026-12-10 18:00" (today) → "today 18:00"; "2026-12-08" → "08.12."; others unchanged. */
    fun dueText(due: String, today: Boolean, s: Strings): String {
        val m = Regex("""(\d{4})-(\d{2})-(\d{2})(?: (\d{2}:\d{2}))?""").matchEntire(due.trim()) ?: return due
        val (_, mo, d, time) = m.destructured
        val day = if (today) s.get(R.string.w_today) else "$d.$mo."
        return if (time.isEmpty()) day else "$day $time"
    }

    fun jobLine(d: WidgetData?, s: Strings): String = d?.jobLine ?: s.get(R.string.w_job_nothing)

    /** "updated 5 min ago"; the last good data stays on screen with its age, a failed refresh only adds "offline". */
    fun updated(fetchedAt: Long, now: Long, failed: Boolean, s: Strings): String {
        if (fetchedAt <= 0) return s.get(if (failed) R.string.w_offline else R.string.w_tap_refresh)
        val min = ((now - fetchedAt).coerceAtLeast(0) / 60_000).toInt()
        val ago = when {
            min < 1 -> s.get(R.string.w_ago_now)
            min < 60 -> s.get(R.string.w_ago_min, min)
            min < 24 * 60 -> s.get(R.string.w_ago_h, min / 60)
            else -> s.get(R.string.w_ago_d, min / (24 * 60))
        }
        val age = s.get(R.string.w_updated, ago)
        return if (failed) "$age · " + s.get(R.string.w_offline) else age
    }

    /**
     * "As of 14:05 · offline" for data older than [STALE_MS], null while it is fresh. A clock time and not an age: it
     * stays true while the widget is not redrawn.
     */
    fun asOf(fetchedAt: Long, now: Long, failed: Boolean, s: Strings, zone: ZoneId = ZoneId.systemDefault()): String? {
        if (fetchedAt <= 0 || now - fetchedAt < STALE_MS) return null
        val at = Instant.ofEpochMilli(fetchedAt).atZone(zone)
        val sameDay = at.toLocalDate() == Instant.ofEpochMilli(now).atZone(zone).toLocalDate()
        val text = s.get(R.string.w_as_of, at.format(DateTimeFormatter.ofPattern(if (sameDay) "HH:mm" else "dd.MM. HH:mm")))
        return if (failed) "$text · " + s.get(R.string.w_offline) else text
    }

    fun fresh(fetchedAt: Long, now: Long): Boolean = fetchedAt > 0 && now - fetchedAt < STALE_MS

    /** Four missed refreshes (every 15 min): the widget says how old its data is. */
    const val STALE_MS = 60 * 60_000L
}

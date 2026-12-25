package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/**
 * One todo (`GET /todos`). [due] is `YYYY-MM-DD` or `YYYY-MM-DD HH:MM`; [remindAt] is `YYYY-MM-DD HH:MM`;
 * [priority] none|low|normal|high; [repeat] none|daily|weekly|monthly|weekdays. Negative ids are todos added offline
 * that the server does not know yet.
 */
data class TodoRow(
    val id: Int,
    val text: String,
    val due: String?,
    val done: Boolean,
    val overdue: Boolean,
    val today: Boolean,
    val project: String? = null,
    val priority: String = "none",
    val repeat: String = "none",
    val remindAt: String? = null,
    /** Newer servers only: who made it (app, kiosk, automation...), its kind, snooze-until, archived, and "far past due". */
    val source: String = "",
    val kind: String = "",
    val showFrom: String? = null,
    val archived: Boolean = false,
    val slipped: Boolean = false,
)

/** The project chip row of the sheet: everything, one project, or the todos without one. */
sealed interface TodoFilter {
    data object All : TodoFilter
    data object NoProject : TodoFilter
    data class Project(val name: String) : TodoFilter
}

object TodosLogic {
    val REPEATS = listOf("none", "daily", "weekly", "monthly", "weekdays")
    val LEVELS = listOf("none", "low", "normal", "high")

    fun parse(o: JSONObject): List<TodoRow> {
        val a = o.optJSONArray("items") ?: return emptyList()
        return (0 until a.length()).mapNotNull { i -> a.optJSONObject(i)?.let(::parseOne) }
    }

    private fun str(o: JSONObject, k: String): String? = if (o.isNull(k)) null else o.optString(k).ifEmpty { null }

    /** Days past due after which an open todo counts as slipped (the server's rule; used when an older server omits `slipped`). */
    const val SLIP_DAYS = 3

    fun parseOne(it: JSONObject, today: LocalDate = LocalDate.now()): TodoRow {
        val due = str(it, "due")
        val kind = str(it, "kind") ?: ""
        val done = it.optBoolean("done")
        return TodoRow(
            it.optInt("id"), it.optString("text"), due, done, it.optBoolean("overdue"), it.optBoolean("today"),
            str(it, "project"), str(it, "priority") ?: "none", str(it, "repeat") ?: "none", str(it, "remind_at"),
            source = str(it, "source") ?: "", kind = kind, showFrom = str(it, "show_from"), archived = it.optBoolean("archived"),
            slipped = if (it.has("slipped") && !it.isNull("slipped")) it.optBoolean("slipped") else slippedLocal(due, kind, done, today),
        )
    }

    /** More than [SLIP_DAYS] days past the due day, open; bills keep their deadline and never slip. */
    fun slippedLocal(due: String?, kind: String, done: Boolean, today: LocalDate): Boolean {
        if (done || due == null || kind == "bill") return false
        val d = runCatching { LocalDate.parse(due.take(10)) }.getOrNull() ?: return false
        return java.time.temporal.ChronoUnit.DAYS.between(d, today) > SLIP_DAYS
    }

    /** Open list without the slipped ones, and the slipped ones (collapsed section at the bottom). */
    fun split(rows: List<TodoRow>): Pair<List<TodoRow>, List<TodoRow>> = rows.partition { !it.slipped }

    /** The Today card's slipped count: the server's `slipped` section (array of rows, `{count, items}` or a number) when present, else null. */
    fun slippedCount(o: JSONObject): Int? {
        if (!o.has("slipped") || o.isNull("slipped")) return null
        o.optJSONArray("slipped")?.let { return it.length() }
        o.optJSONObject("slipped")?.let { s -> return if (s.has("count")) s.optInt("count") else s.optJSONArray("items")?.length() ?: 0 }
        return if (o.optInt("slipped", -1) >= 0) o.optInt("slipped") else null
    }

    /** Local fallback for [slippedCount]: Today todo rows whose detail reads "overdue since DD.MM." more than [SLIP_DAYS] days ago. */
    fun slippedFromDetails(details: List<String>, today: LocalDate): Int = details.count { slippedDetail(it, today) }

    fun slippedDetail(detail: String, today: LocalDate): Boolean {
        if (!detail.startsWith("overdue")) return false
        val m = Regex("""(\d{1,2})\.(\d{1,2})\.""").find(detail) ?: return false
        val day = m.groupValues[1].toInt()
        val month = m.groupValues[2].toInt()
        val d = runCatching { LocalDate.of(today.year, month, day) }.getOrNull() ?: return false
        val due = if (d.isAfter(today)) d.minusYears(1) else d
        return java.time.temporal.ChronoUnit.DAYS.between(due, today) > SLIP_DAYS
    }

    fun toJson(items: List<TodoRow>): JSONObject = JSONObject().put(
        "items",
        JSONArray(
            items.map { t ->
                JSONObject().put("id", t.id).put("text", t.text).put("due", t.due ?: JSONObject.NULL).put("done", t.done)
                    .put("overdue", t.overdue).put("today", t.today).put("project", t.project ?: JSONObject.NULL)
                    .put("priority", t.priority).put("repeat", t.repeat).put("remind_at", t.remindAt ?: JSONObject.NULL)
                    .put("source", t.source).put("kind", t.kind).put("show_from", t.showFrom ?: JSONObject.NULL)
                    .put("archived", t.archived).put("slipped", t.slipped)
            },
        ),
    )

    /** The top-3 focus todos of `GET /today` (`focus`) and the count of the others (`more`). */
    fun parseFocus(o: JSONObject): Pair<List<TodoRow>, Int> {
        val a = o.optJSONArray("focus")
        val rows = (0 until (a?.length() ?: 0)).mapNotNull { i -> a!!.optJSONObject(i)?.let(::parseOne) }
        return rows to o.optInt("more", 0)
    }

    /** The due date a quick chip stands for: 0 = none, 1 = today, 2 = tomorrow, 3 = in a week. */
    fun dueFor(choice: Int, today: LocalDate): String? = when (choice) {
        1 -> today.toString()
        2 -> today.plusDays(1).toString()
        3 -> today.plusDays(7).toString()
        else -> null
    }

    /** The reminder a chip stands for: 0 = none, 1 = in an hour, 2 = 18:00 today (null when passed), 3 = 09:00 tomorrow. */
    fun remindFor(choice: Int, now: LocalDateTime): String? {
        val f = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")
        return when (choice) {
            1 -> now.plusHours(1).withSecond(0).withNano(0).format(f)
            2 -> now.toLocalDate().atTime(18, 0).takeIf { it.isAfter(now) }?.format(f)
            3 -> now.toLocalDate().plusDays(1).atTime(9, 0).format(f)
            else -> null
        }
    }

    fun addBody(text: String, due: String?): JSONObject = JSONObject().put("text", text.trim()).apply { due?.let { put("due", it) } }

    /** Body of `POST /todos` with every optional field that is set. */
    fun addBody(text: String, due: String?, project: String?, priority: String = "none", repeat: String = "none", remindAt: String? = null): JSONObject =
        addBody(text, due).apply {
            project?.takeIf { it.isNotBlank() }?.let { put("project", it.trim()) }
            if (priority != "none") put("priority", priority)
            if (repeat != "none") put("repeat", repeat)
            remindAt?.let { put("remind_at", it) }
        }

    fun canAdd(text: String) = text.isNotBlank()

    /** A due string from a picked [date] ("yyyy-MM-dd") and an optional [time] ("HH:mm"). */
    fun dueAt(date: String, time: String?): String = if (time.isNullOrBlank()) date else "$date $time"

    /** The "HH:mm" part of a due string, null for a date-only due. */
    fun dueTime(due: String?): String? = due?.drop(11)?.takeIf { it.length >= 5 }?.take(5)

    /** "HH:mm" for a picked hour and minute. */
    fun clock(hour: Int, minute: Int): String = "%02d:%02d".format(hour, minute)

    /** A project the quick line can carry as `#name` (one word); other names go through the plain add. */
    fun hashable(project: String) = project.isNotBlank() && project.none { it.isWhitespace() || it == '#' }

    /** The natural-language line for `POST /todos/quick`, with the list's project as `#project` unless the line names one. */
    fun quickText(text: String, project: String?): String {
        val t = text.trim()
        return if (project != null && hashable(project) && !t.contains('#')) "$t #$project" else t
    }

    /** "12.12." or "12.12. 14:30" for a due string. */
    fun dueLabel(due: String): String {
        val day = due.take(10).split("-")
        if (day.size != 3) return due
        val time = due.drop(11).takeIf { it.length >= 5 }?.take(5)
        return "${day[2]}.${day[1]}." + (time?.let { " $it" } ?: "")
    }

    /** The list without [id] (ticked or deleted), shown at once while the request runs. */
    fun without(items: List<TodoRow>, id: Int) = items.filter { it.id != id }

    // ---- projects ----

    /** Open projects with their counts; names differing only in case are one project (the first spelling shows). */
    fun projects(items: List<TodoRow>): List<Pair<String, Int>> =
        items.filter { !it.done && it.project != null }.groupBy { it.project!!.lowercase() }
            .map { (_, v) -> v.first().project!! to v.size }.sortedBy { it.first.lowercase() }

    fun noneOpen(items: List<TodoRow>) = items.count { !it.done && it.project == null }

    fun forFilter(items: List<TodoRow>, f: TodoFilter): List<TodoRow> = when (f) {
        TodoFilter.All -> items
        TodoFilter.NoProject -> items.filter { it.project == null }
        is TodoFilter.Project -> items.filter { it.project.equals(f.name, ignoreCase = true) }
    }

    /** A filter whose project has no open todo left falls back to All. */
    fun validFilter(items: List<TodoRow>, f: TodoFilter): TodoFilter =
        if (f is TodoFilter.Project && items.none { it.project.equals(f.name, ignoreCase = true) }) TodoFilter.All else f

    /** The project an add on this list uses. */
    fun projectOf(f: TodoFilter): String? = (f as? TodoFilter.Project)?.name

    // ---- offline ops (JSON in the outbox, ids `td:<op>:<id>`) ----

    const val ADD = "add"
    const val QUICK = "quick"

    /** Takes back an add that may have reached the server although its answer was lost (JSON `{client_id, text}`). */
    const val CANCEL = "cancel"
    const val DONE = "done"
    const val EDIT = "edit"
    const val DEL = "del"
    const val SNOOZE = "snooze"
    const val RESCHEDULE = "reschedule"
    const val ARCHIVE = "archive"
    const val ACCEPT = "accept"
    const val DROP = "drop"

    /** The ops on one existing todo that carry a `client_id` (the server applies a re-sent one once). */
    val ID_OPS = listOf(SNOOZE, RESCHEDULE, ARCHIVE, ACCEPT, DROP)

    /** An op on one existing todo: [extra] fields on top, and a fresh `client_id`. */
    fun idOp(op: String, id: Int, extra: JSONObject = JSONObject()): JSONObject =
        JSONObject().put("op", op).put("id", id).put("client_id", "td-" + java.util.UUID.randomUUID())
            .also { o -> extra.keys().forEach { o.put(it, extra.get(it)) } }

    /** Snooze: hide until [showFrom] ("yyyy-MM-dd"). */
    fun snoozeOp(id: Int, showFrom: String) = idOp(SNOOZE, id, JSONObject().put("show_from", showFrom))

    /** Reschedule: [whenDue] is "yyyy-MM-dd" or "someday". */
    fun rescheduleOp(id: Int, whenDue: String) = idOp(RESCHEDULE, id, JSONObject().put("when", whenDue))

    /** The date a sheet choice stands for: 0 Tomorrow, 1 Next week (next Monday), anything else Someday (null). */
    fun snoozeDate(choice: Int, today: LocalDate): String? = when (choice) {
        0 -> today.plusDays(1).toString()
        1 -> today.plusDays((8 - today.dayOfWeek.value).toLong()).toString()
        else -> null
    }

    /** Request body of the PATCH behind a snooze or archive op, with its `client_id`. */
    fun patchBody(op: JSONObject): JSONObject = JSONObject().also { b ->
        when (op.optString("op")) {
            SNOOZE -> b.put("show_from", op.optString("show_from"))
            ARCHIVE -> b.put("archived", true)
        }
        op.optString("client_id").ifEmpty { null }?.let { b.put("client_id", it) }
    }

    /** Body of `POST /todos/{id}/reschedule|accept|drop`. */
    fun postBody(op: JSONObject): JSONObject = JSONObject().also { b ->
        if (op.optString("op") == RESCHEDULE) b.put("when", op.optString("when"))
        op.optString("client_id").ifEmpty { null }?.let { b.put("client_id", it) }
    }

    /** The inbox list without the items a queued accept/drop already handled. */
    fun inboxWithPending(items: List<TodoRow>, ops: List<JSONObject>): List<TodoRow> {
        val gone = ops.filter { it.optString("op") == ACCEPT || it.optString("op") == DROP }.map { it.optInt("id") }.toSet()
        return items.filter { it.id !in gone }
    }

    fun opId(op: String, id: Int) = "td:$op:$id"

    fun isLocal(id: Int) = id < 0

    /** A fresh negative id for a todo made offline. */
    fun tempId(seed: Long): Int = -((Math.abs(seed % 1_000_000_000L)).toInt() + 1)

    /** [at] = when it was typed (ms): "tomorrow" counts from then, however late it is sent. */
    fun addOp(tid: Int, text: String, quick: Boolean, project: String?, fields: JSONObject = JSONObject(), at: Long = System.currentTimeMillis()): JSONObject =
        JSONObject().put("op", if (quick) QUICK else ADD).put("tid", tid).put("text", text.trim())
            .put("at", at / 1000)
            .put("client_id", "td-" + java.util.UUID.randomUUID()) // the server drops a re-sent add with the same id
            .apply { project?.let { put("project", it) } }.also { o -> fields.keys().forEach { o.put(it, fields.get(it)) } }

    /** [prev] with [fields] on top (null = clear); the fields of one queued edit or of a todo not sent yet. */
    fun mergeFields(prev: JSONObject?, fields: JSONObject): JSONObject {
        val out = JSONObject(prev?.toString() ?: "{}")
        fields.keys().forEach { out.put(it, fields.get(it)) }
        return out
    }

    private val EDIT_KEYS = listOf("text", "due", "project", "priority", "repeat", "remind_at", "horizon", "show_from", "kind", "archived")

    /** The row with the edited [f] applied (`due`, `project`, `remind_at` may be null to clear). */
    fun applyFields(t: TodoRow, f: JSONObject): TodoRow {
        fun s(k: String, old: String?) = if (f.has(k)) (if (f.isNull(k)) null else f.optString(k).ifEmpty { null }) else old
        return t.copy(
            text = if (f.has("text")) f.optString("text") else t.text,
            due = s("due", t.due), project = s("project", t.project),
            priority = if (f.has("priority")) f.optString("priority") else t.priority,
            repeat = if (f.has("repeat")) f.optString("repeat") else t.repeat,
            remindAt = s("remind_at", t.remindAt),
        )
    }

    /** The edit fields of [f] only (what `PATCH /todos/{id}` accepts besides `done`). */
    fun editBody(f: JSONObject): JSONObject = JSONObject().also { o -> EDIT_KEYS.filter { f.has(it) }.forEach { o.put(it, f.get(it)) } }

    /** [items] with [row] back at [index] (clamped); no duplicate when it is already there. */
    fun insertAt(items: List<TodoRow>, index: Int, row: TodoRow): List<TodoRow> =
        if (items.any { it.id == row.id }) items else items.toMutableList().also { it.add(index.coerceIn(0, it.size), row) }

    /** The server's list with the queued changes on top, in queue order (adds are appended, done/del remove, edits patch). */
    fun withPending(items: List<TodoRow>, ops: List<JSONObject>): List<TodoRow> {
        var l = items
        for (o in ops) {
            val id = o.optInt("id")
            when (o.optString("op")) {
                ADD, QUICK -> l = l + applyFields(TodoRow(o.optInt("tid"), o.optString("text"), null, false, false, false), o)
                DONE, DEL -> l = without(l, id)
                CANCEL -> l = l.filterNot { it.text == o.optString("text") }
                EDIT -> l = l.map { if (it.id == id) applyFields(it, o) else it }
                SNOOZE, ARCHIVE -> l = without(l, id) // hidden until the date / archived
                RESCHEDULE -> l = l.map {
                    if (it.id != id) it else it.copy(due = o.optString("when").takeIf { w -> w.isNotEmpty() && w != "someday" }, slipped = false, overdue = false)
                }
            }
        }
        return l
    }

    /** True when the row has something to show under its text (a chip). */
    fun hasMeta(t: TodoRow) = t.due != null || t.project != null || t.repeat != "none" || t.remindAt != null
}

/** `GET /messages/latest`: the last message received, the last one sent, and who can be written to. */
data class MessageLine(val person: String, val text: String, val at: String, val unread: Boolean = false)

data class MessagesView(val received: MessageLine?, val sent: MessageLine?, val to: List<String>)

object MessagesLogic {
    fun parse(o: JSONObject): MessagesView {
        fun line(x: JSONObject?) = x?.let { MessageLine(it.optString("person"), it.optString("text"), it.optString("at"), it.optBoolean("unread")) }
        val to = o.optJSONArray("to")
        return MessagesView(
            line(o.optJSONObject("message")), line(o.optJSONObject("sent")),
            (0 until (to?.length() ?: 0)).map { to!!.optString(it) },
        )
    }

    fun sendBody(text: String, to: String?): JSONObject = JSONObject().put("text", text.trim()).apply { if (!to.isNullOrBlank()) put("to", to) }

    fun canSend(text: String) = text.isNotBlank()
}

/** Pure rules for the Home tab's quick actions (all lights off with Undo, scene suggestions by time of day). */
object HomeLogic {
    /** Requests that switch every light off: the one "all" group, else each room's group and the loose lights. */
    fun offBodies(s: HomeState): List<JSONObject> {
        val all = s.allGroupedLight
        if (all != null) return listOf(lightBody("grouped_light", all, false, null))
        val groups = s.groups.map { it.groupedLight }.filter { it.isNotEmpty() }.map { lightBody("grouped_light", it, false, null) }
        return groups + s.otherLights.filter { it.on }.map { lightBody("light", it.id, false, null) }
    }

    /** Requests that put the lights that were on in [before] back (their brightness included). */
    fun restoreBodies(before: HomeState): List<JSONObject> {
        val lights = before.groups.flatMap { it.lights } + before.otherLights
        return lights.filter { it.on }.map { l -> lightBody("light", l.id, true, l.brightness.takeIf { l.dimmable }) }
    }

    private fun lightBody(type: String, id: String, on: Boolean, brightness: Int?): JSONObject =
        JSONObject().put("action", "light").put("type", type).put("id", id).put("on", on).apply { brightness?.let { put("brightness", it) } }

    enum class Period { MORNING, DAY, EVENING, NIGHT }

    fun period(hour: Int): Period = when (hour) {
        in 5..9 -> Period.MORNING
        in 10..16 -> Period.DAY
        in 17..21 -> Period.EVENING
        else -> Period.NIGHT
    }

    /** Scene name fragments (English and German Hue names) that fit a time of day, best first. */
    private fun keywords(p: Period): List<String> = when (p) {
        Period.MORNING -> listOf("energi", "bright", "hell", "concentrate", "konzentr")
        Period.DAY -> listOf("concentrate", "konzentr", "bright", "hell", "energi")
        Period.EVENING -> listOf("relax", "entspann", "read", "lesen", "dimmed", "gedimmt", "sunset")
        Period.NIGHT -> listOf("nightlight", "nachtlicht", "rest", "dimmed", "gedimmt")
    }

    data class Suggestion(val room: String, val scene: HomeScene)

    /** Up to [max] (room, scene) pairs that fit [hour]: one per keyword, active scenes skipped. */
    fun suggestions(s: HomeState, hour: Int, max: Int = 3): List<Suggestion> {
        val out = mutableListOf<Suggestion>()
        for (k in keywords(period(hour))) {
            val hit = s.groups.firstNotNullOfOrNull { g ->
                g.scenes.firstOrNull { !it.active && it.name.contains(k, ignoreCase = true) }?.let { Suggestion(g.name, it) }
            }
            if (hit != null && out.none { it.scene.id == hit.scene.id }) out += hit
            if (out.size >= max) break
        }
        return out
    }
}

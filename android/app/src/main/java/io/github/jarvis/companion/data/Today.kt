package io.github.jarvis.companion.data

import org.json.JSONObject
import java.time.OffsetDateTime

/** What a Today row's pill does: CHAT prefills the composer, ACTION sends right away, URL opens a link. */
enum class TodayActionKind { CHAT, ACTION, URL }

data class TodayAction(val label: String, val kind: TodayActionKind, val value: String)

data class TodayItem(
    /** ISO time with offset, null for untimed rows (all-day, overdue, waiting). */
    val time: String?,
    val kind: String,
    val title: String,
    val detail: String,
    val done: Boolean,
    val action: TodayAction?,
    /** Spoiler guard (interests): [title] is already masked, [fullTitle] is the real text shown after a tap. */
    val spoiler: Boolean = false,
    val fullTitle: String? = null,
    /** The Inbox item a waiting job or decision row stands for ("job:<id>"), empty otherwise. */
    val inboxId: String = "",
) {
    /** "HH:MM" in the server's wall time, or a short tag for untimed rows. */
    val clock: String
        get() = time?.let(::hhmm) ?: when (kind) {
            "event" -> "ALL DAY"
            "todo" -> "DUE"
            "job", "decision" -> "NOW"
            else -> "–"
        }
}

/** One row of the "This week" card (`week` on `/today`): [date] ISO day, [time] "HH:MM" or null. */
data class WeekItem(val date: String, val time: String?, val kind: String, val title: String, val detail: String)

/** Today's forecast (`weather` on `/today`). */
data class DayWeather(val min: Int, val max: Int, val rainPct: Int?, val sky: String)

/** [week] is null on servers without it (the card hides then). */
data class TodayData(
    val date: String,
    val items: List<TodayItem>,
    val week: List<WeekItem>? = null,
    val weather: DayWeather? = null,
    /** The top 3 open todos (`focus`) and how many more are open (`more`). */
    val focus: List<TodoRow> = emptyList(),
    val moreTodos: Int = 0,
    /** Count of the server's separate `slipped` section (far-overdue todos); null on servers without it. */
    val slipped: Int? = null,
)

fun hhmm(iso: String): String? = runCatching {
    val t = OffsetDateTime.parse(iso).toLocalTime()
    "%02d:%02d".format(t.hour, t.minute)
}.getOrNull()

fun parseToday(o: JSONObject): TodayData {
    val arr = o.optJSONArray("items")
    val items = (0 until (arr?.length() ?: 0)).mapNotNull { i ->
        val it = arr!!.optJSONObject(i) ?: return@mapNotNull null
        val a = it.optJSONObject("action")
        val action = a?.let {
            val kind = when (a.optString("kind")) {
                "chat" -> TodayActionKind.CHAT
                "action" -> TodayActionKind.ACTION
                "url" -> TodayActionKind.URL
                else -> null
            }
            val value = a.optString("value")
            if (kind == null || (value.isEmpty() && kind != TodayActionKind.CHAT)) null
            else TodayAction(a.optString("label").ifEmpty { "Open" }, kind, value)
        }
        TodayItem(
            time = if (it.isNull("time")) null else it.optString("time").ifEmpty { null },
            kind = it.optString("kind"),
            title = it.optString("title"),
            detail = it.optString("detail"),
            done = it.optBoolean("done"),
            action = action,
            spoiler = it.optBoolean("spoiler"),
            fullTitle = if (it.isNull("full_title")) null else it.optString("full_title").ifEmpty { null },
            inboxId = it.optString("inbox_id"),
        )
    }
    val w = o.optJSONArray("week")
    val week = w?.let { arr2 ->
        (0 until arr2.length()).mapNotNull { i ->
            val x = arr2.optJSONObject(i) ?: return@mapNotNull null
            val date = x.optString("date").ifEmpty { return@mapNotNull null }
            WeekItem(date, if (x.isNull("time")) null else x.optString("time").ifEmpty { null }, x.optString("kind"), x.optString("title"), x.optString("detail"))
        }
    }
    val weather = o.optJSONObject("weather")?.takeIf { it.has("max") }?.let {
        DayWeather(it.optInt("min"), it.optInt("max"), if (it.isNull("rain_pct")) null else it.optInt("rain_pct"), it.optString("sky"))
    }
    val (focus, more) = TodosLogic.parseFocus(o)
    return TodayData(o.optString("date"), items, week, weather, focus, more, TodosLogic.slippedCount(o))
}

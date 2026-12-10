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

data class TodayData(val date: String, val items: List<TodayItem>)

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
        )
    }
    return TodayData(o.optString("date"), items)
}

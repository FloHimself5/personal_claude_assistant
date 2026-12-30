package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import org.json.JSONArray
import org.json.JSONObject

/** One idea on the couple's bucket list (`/us/bucket`). Votes are private and never part of this. */
data class BucketItem(
    val id: Int,
    val title: String,
    val kind: String,
    val link: String,
    val doneAt: String?,
    val doneNote: String,
)

data class BucketState(val deck: List<BucketItem>, val matches: List<BucketItem>, val done: List<BucketItem>)

/** A date-night proposal (`/us/date/proposals`): an evening that is free in the user's own calendar. */
data class DateProposal(val day: String, val start: String, val title: String, val hints: List<String>, val link: String)

object UsParse {
    private fun items(a: JSONArray?): List<BucketItem> = (0 until (a?.length() ?: 0)).map {
        val o = a!!.getJSONObject(it)
        BucketItem(
            o.getInt("id"), o.getString("title"), o.optString("kind"), o.optString("link"),
            o.optString("done_at").takeIf { d -> d.isNotEmpty() && d != "null" }, o.optString("done_note"),
        )
    }

    fun bucket(o: JSONObject) = BucketState(items(o.optJSONArray("deck")), items(o.optJSONArray("matches")), items(o.optJSONArray("done")))

    fun proposals(o: JSONObject): List<DateProposal> {
        val a = o.optJSONArray("proposals") ?: return emptyList()
        return (0 until a.length()).map {
            val p = a.getJSONObject(it)
            val h = p.optJSONArray("hints")
            DateProposal(
                p.optString("day"), p.optString("start"), p.optString("title"),
                (0 until (h?.length() ?: 0)).map { i -> h!!.getString(i) }, p.optString("link"),
            )
        }
    }

    /** The time part ("19:30") of an ISO start. */
    fun time(start: String): String = if (start.length >= 16) start.substring(11, 16) else start

    /** Horizontal drag distance (dp) that counts as a swipe; right = yes, left = no. */
    fun swipeVote(dx: Float, threshold: Float = 120f): String? = when {
        dx >= threshold -> "yes"
        dx <= -threshold -> "no"
        else -> null
    }

    /** Drag progress -1..1 (left = no, right = yes) for the card tint and tilt; [dxDp] in dp. */
    fun dragProgress(dxDp: Float, threshold: Float = 120f): Float = (dxDp / threshold).coerceIn(-1f, 1f)

    /** "2026-12-07" or a full ISO timestamp as a short readable date in [locale]; the input when it is not a date. */
    fun dateLabel(iso: String?, locale: java.util.Locale = java.util.Locale.getDefault()): String {
        val raw = iso.orEmpty()
        val d = runCatching { java.time.LocalDate.parse(raw.take(10)) }.getOrNull() ?: return raw
        return d.format(java.time.format.DateTimeFormatter.ofLocalizedDate(java.time.format.FormatStyle.MEDIUM).withLocale(locale))
    }
}

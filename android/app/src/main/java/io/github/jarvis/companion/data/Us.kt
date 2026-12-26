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

/** One person's coarse presence (`/us/presence`): home, away, on_the_way (+ [etaMin]), paused, unknown, off. */
data class PresenceState(val state: String, val etaMin: Int? = null)

/** `/us/presence`: what I share ([me], [paused]) and the partner's state; never places or coordinates. */
data class PresenceInfo(
    val share: Boolean,
    val me: PresenceState,
    val paused: Boolean,
    val pausedUntil: String?,
    val partnerName: String?,
    val partner: PresenceState?,
    /** The server gets this phone's location; without it there is nothing to share (older servers: assumed). */
    val location: Boolean = true,
    /** The server has the person's own switch (not up to 0.8.12: there only pause and resume work). */
    val canSwitch: Boolean = true,
)

object UsParse {
    private fun eta(o: JSONObject): Int? = if (o.isNull("eta_min")) null else o.optInt("eta_min").takeIf { it > 0 }

    fun presence(o: JSONObject): PresenceInfo {
        val me = o.optJSONObject("me") ?: JSONObject()
        val p = o.optJSONObject("partner")
        return PresenceInfo(
            share = o.optBoolean("share"),
            me = PresenceState(me.optString("state", "off"), eta(me)),
            paused = me.optBoolean("paused"),
            pausedUntil = me.optString("paused_until").takeIf { it.isNotEmpty() && it != "null" },
            partnerName = p?.optString("name")?.takeIf { it.isNotEmpty() },
            partner = p?.let { PresenceState(it.optString("state", "unknown"), eta(it)) },
            location = o.optBoolean("location", true),
            canSwitch = o.has("location"),
        )
    }

    /** "on the way · ~20 min", "home", ... in the app language. */
    fun presenceLabel(p: PresenceState, s: Strings): String = when (p.state) {
        "home" -> s.get(R.string.us_pres_home)
        "away" -> s.get(R.string.us_pres_away)
        "on_the_way" -> if (p.etaMin != null) s.get(R.string.us_pres_on_way_eta, p.etaMin) else s.get(R.string.us_pres_on_way)
        "paused" -> s.get(R.string.us_pres_paused)
        "off" -> s.get(R.string.us_pres_off)
        else -> s.get(R.string.us_pres_unknown)
    }

    /** "Sam: home" for the My day card, null when there is no partner. */
    fun partnerLine(info: PresenceInfo?, s: Strings): String? {
        val p = info?.partner ?: return null
        return "${info.partnerName ?: s.get(R.string.us_pres_partner)}: ${presenceLabel(p, s)}"
    }

    /** What the partner gets from me right now: "home", "Paused until 19:00", "not shared". */
    fun mineLine(p: PresenceInfo, s: Strings): String = when {
        !p.share -> s.get(R.string.us_pres_off)
        p.paused -> p.pausedUntil?.let { s.get(R.string.us_pres_paused_until, time(it)) } ?: s.get(R.string.us_pres_paused)
        else -> presenceLabel(p.me, s)
    }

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

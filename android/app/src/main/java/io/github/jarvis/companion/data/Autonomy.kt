package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId

/** One autonomous action of the "Jarvis did" feed (`GET /autonomy/feed`); times are epoch seconds. */
data class DidItem(
    val id: String,
    val kind: String,
    val kindTitle: String,
    val title: String,
    /** `silent`, `tell` or `ask`. */
    val level: String,
    /** `done`, `undone`, `failed`, `pending`, `approved` or `denied`. */
    val state: String,
    val created: Long,
    val expires: Long?,
    val canUndo: Boolean,
    val canDecide: Boolean,
    /** `you` when the user answered it (an inbox answer or an approved or denied ask), else empty. */
    val answeredBy: String = "",
    /** What the user answered (label or text) of a `kind: inbox` row. */
    val answer: String = "",
    val inboxId: String = "",
) {
    /** A row the user answered in the inbox: shown as "Answered by you". */
    val answeredByYou: Boolean get() = kind == "inbox" && state == "answered" && answeredBy == "you"
}

/** The feed's `meta`: switch and the 90 % usage deferral. */
data class DidMeta(
    val enabled: Boolean = true,
    val killSwitch: Boolean = false,
    val usagePercent: Double? = null,
    val threshold: Double? = null,
    val deferring: Boolean = false,
    val resetsAt: Long? = null,
) {
    /** On = the framework is enabled and not paused. */
    val on: Boolean get() = enabled && !killSwitch
}

data class DidFeed(val items: List<DidItem>, val meta: DidMeta)

/** One automation kind of `GET /autonomy/levels`. */
data class LevelKind(
    val name: String,
    val label: String,
    val level: String,
    val cap: String,
    val lowered: Boolean,
    val suggestRaise: Boolean,
) {
    /** Hard-never kinds (cap off) cannot be raised at all. */
    val locked: Boolean get() = cap == AutonomyLogic.OFF
}

data class LevelsData(val kinds: List<LevelKind>, val allowed: List<String>, val enabled: Boolean, val killSwitch: Boolean)

/** A day of the feed (local date), newest action first. */
data class DidDay(val date: LocalDate, val items: List<DidItem>)

/** What a row says about its state: `done`, `undone`, `failed`, `pending`, `denied` or `expired` (an ask nobody can decide any more). */
fun DidItem.shownState(): String = when {
    state == "approved" -> "done"
    state == "answered" -> "answered"
    state == "pending" && !canDecide -> "expired"
    else -> state
}

/** Pure rules of the Jarvis did page and My day card (unit-tested). */
object AutonomyLogic {
    const val OFF = "off"
    val ORDER = listOf("off", "ask", "tell", "silent")
    const val DAY_SEC = 86_400L

    private fun JSONArray.objs(): List<JSONObject> = (0 until length()).mapNotNull { optJSONObject(it) }

    private fun JSONObject.num(key: String): Double? = if (isNull(key) || !has(key)) null else optDouble(key).takeIf { !it.isNaN() }

    fun item(o: JSONObject) = DidItem(
        o.optString("id"), o.optString("kind"), o.optString("kind_title").ifBlank { o.optString("kind") },
        o.optString("title"), o.optString("level", "silent"), o.optString("state", "done"),
        o.optDouble("created", 0.0).toLong(), o.num("expires")?.toLong(),
        o.optBoolean("can_undo"), o.optBoolean("can_decide"),
        o.optString("answered_by"), o.optString("answer"), o.optString("inbox_id"),
    )

    fun parseMeta(m: JSONObject?): DidMeta {
        m ?: return DidMeta()
        val u = m.optJSONObject("usage")
        return DidMeta(
            m.optBoolean("enabled", true), m.optBoolean("kill_switch"),
            u?.num("percent"), u?.num("threshold"), u?.optBoolean("deferring") ?: false, u?.num("resets_at")?.toLong(),
        )
    }

    fun parseFeed(o: JSONObject) = DidFeed(o.optJSONArray("items")?.objs().orEmpty().map(::item), parseMeta(o.optJSONObject("meta")))

    fun parseLevels(o: JSONObject): LevelsData {
        val labels = o.optJSONObject("labels")
        val kinds = o.optJSONArray("kinds")?.objs().orEmpty().map { k ->
            val name = k.optString("name")
            LevelKind(
                name, labels?.optString(name).orEmpty().ifBlank { k.optString("title").ifBlank { name } },
                k.optString("level", OFF), k.optString("cap", OFF), k.optBoolean("lowered"), k.optBoolean("suggest_raise"),
            )
        }
        val allowed = o.optJSONArray("levels_allowed")?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty().ifEmpty { ORDER }
        return LevelsData(kinds, allowed, o.optBoolean("enabled", true), o.optBoolean("kill_switch"))
    }

    /** Items grouped by local day, newest day first, newest item first within a day. */
    fun groupByDay(items: List<DidItem>, zone: ZoneId): List<DidDay> =
        items.sortedByDescending { it.created }
            .groupBy { Instant.ofEpochSecond(it.created).atZone(zone).toLocalDate() }
            .map { (d, list) -> DidDay(d, list) }
            .sortedByDescending { it.date }

    /** Seconds left to undo, or null when the item cannot be undone (any more). */
    fun undoLeft(item: DidItem, nowSec: Long): Long? {
        val end = item.expires ?: return null
        return if (item.canUndo && end > nowSec) end - nowSec else null
    }

    /** "until 14:30" clock of the undo window. */
    fun undoUntil(item: DidItem, zone: ZoneId): LocalTime? =
        item.expires?.let { Instant.ofEpochSecond(it).atZone(zone).toLocalTime().withSecond(0).withNano(0) }

    fun clock(epochSec: Long, zone: ZoneId): LocalTime = Instant.ofEpochSecond(epochSec).atZone(zone).toLocalTime().withSecond(0).withNano(0)

    /** Actions that really ran (or were undone) in the last 24 h; asks, denials, failures and system housekeeping do not count. */
    fun recentCount(items: List<DidItem>, nowSec: Long): Int =
        items.count { it.created > nowSec - DAY_SEC && it.state in RAN && !it.kind.startsWith("system.") }

    /** Asks waiting for a decision. */
    fun pending(items: List<DidItem>, nowSec: Long): Int = items.count { it.state == "pending" && it.canDecide && (it.expires ?: Long.MAX_VALUE) > nowSec }

    private val RAN = setOf("done", "approved", "undone")

    /** Levels the user may pick for [kind]: up to its cap, in order. */
    fun choices(kind: LevelKind, allowed: List<String> = ORDER): List<String> {
        val capRank = ORDER.indexOf(kind.cap).takeIf { it >= 0 } ?: 0
        return allowed.filter { l -> ORDER.indexOf(l).let { it in 0..capRank } }.sortedBy { ORDER.indexOf(it) }
    }

    /** The request body for one level change. */
    fun levelBody(kind: String, level: String): JSONObject = JSONObject().put("levels", JSONObject().put(kind, level))

    fun killBody(paused: Boolean): JSONObject = JSONObject().put("kill_switch", paused)
}

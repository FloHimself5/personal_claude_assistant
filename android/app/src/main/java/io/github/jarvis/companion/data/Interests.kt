package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.temporal.ChronoUnit

/** One followed interest (`/interests`, `features.interests`). [status] is active, muted (until [mutedUntil]) or suggested. */
data class Interest(
    val id: Int,
    val name: String,
    val kind: String,
    val kindLabel: String,
    val strength: Int,
    val watchFor: List<String>,
    val status: String,
    val mutedUntil: String?,
    val spoiler: Boolean,
    /** "me" or "us" (shared with the partner). */
    val scope: String = "me",
)

/** One "For you" candidate. With the spoiler guard on, [title] is already masked by the server and [fullTitle] holds the real text. */
data class ForYouItem(
    val interestId: Int,
    val interest: String,
    val kind: String,
    val type: String,
    val title: String,
    val url: String?,
    val spoiler: Boolean,
    val fullTitle: String?,
)

data class InterestKind(val key: String, val label: String)

data class InterestsData(val interests: List<Interest>, val kinds: List<InterestKind>)

/** One shared-interest row (`/interests/shared`): only name and kind ever cross. */
data class SharedItem(val key: String, val name: String, val kind: String)

/** [enabled] is false without a partner / the us feature; [partner] is the partner's display name. */
data class SharedData(
    val enabled: Boolean = false,
    val partner: String = "",
    val shared: List<SharedItem> = emptyList(),
    val waiting: List<SharedItem> = emptyList(),
    val declined: List<SharedItem> = emptyList(),
)

/** A line of "Why did I get this?" (`/interests/{id}/why`). */
data class WhyEvent(val type: String, val title: String, val source: String, val score: Double, val passes: Boolean, val spoiler: Boolean, val fullTitle: String?)

data class InterestWhy(val rule: String, val sources: List<String>, val events: List<WhyEvent>)

object InterestsLogic {
    val MUTE_DAYS = listOf(7, 30)
    const val MAX_STRENGTH = 3

    private fun JSONArray.objs(): List<JSONObject> = (0 until length()).mapNotNull { optJSONObject(it) }
    private fun JSONArray.strs(): List<String> = (0 until length()).map { optString(it) }.filter { it.isNotBlank() }
    private fun JSONObject.str(key: String): String? = if (isNull(key)) null else optString(key).ifBlank { null }

    fun interest(o: JSONObject) = Interest(
        o.optInt("id"), o.optString("name"), o.optString("kind"), o.optString("kind_label"),
        o.optInt("strength", 2).coerceIn(1, MAX_STRENGTH), o.optJSONArray("watch_for")?.strs().orEmpty(),
        o.optString("status", "active"), o.str("muted_until"), o.optBoolean("spoiler"), o.optString("scope", "me"),
    )

    fun parse(o: JSONObject) = InterestsData(
        o.optJSONArray("interests")?.objs().orEmpty().map(::interest),
        o.optJSONArray("kinds")?.objs().orEmpty().map { InterestKind(it.optString("key"), it.optString("label")) },
    )

    private fun sharedItems(a: JSONArray?) = a?.objs().orEmpty().map { SharedItem(it.optString("key"), it.optString("name"), it.optString("kind")) }

    fun shared(o: JSONObject) = SharedData(
        o.optBoolean("enabled", true), o.optString("partner"),
        sharedItems(o.optJSONArray("shared")), sharedItems(o.optJSONArray("waiting")), sharedItems(o.optJSONArray("declined")),
    )

    /** The Share action fits an interest that is neither shared nor already waiting for the partner. */
    fun canShare(i: Interest, shared: SharedData): Boolean =
        shared.enabled && i.scope != "us" && shared.waiting.none { it.name.equals(i.name, ignoreCase = true) }

    fun forYou(o: JSONObject): List<ForYouItem> = o.optJSONArray("items")?.objs().orEmpty().map {
        ForYouItem(
            it.optInt("interest_id"), it.optString("interest"), it.optString("kind"), it.optString("type"),
            it.optString("title"), it.str("url"), it.optBoolean("spoiler"), it.str("full_title"),
        )
    }

    fun why(o: JSONObject) = InterestWhy(
        o.optString("rule"), o.optJSONArray("sources")?.strs().orEmpty(),
        o.optJSONArray("events")?.objs().orEmpty().map {
            WhyEvent(it.optString("type"), it.optString("title"), it.optString("source"), it.optDouble("score"), it.optBoolean("passes"), it.optBoolean("spoiler"), it.str("full_title"))
        },
    )

    /** Request body for add / edit: the watch-for text is comma separated. */
    fun body(name: String, kind: String?, strength: Int, watchFor: String, spoiler: Boolean): JSONObject = JSONObject()
        .put("name", name.trim()).apply { if (kind != null) put("kind", kind) }
        .put("strength", strength.coerceIn(1, MAX_STRENGTH))
        .put("watch_for", JSONArray(splitWatch(watchFor))).put("spoiler", spoiler)

    fun splitWatch(text: String): List<String> = text.split(',', '\n').map { it.trim() }.filter { it.isNotEmpty() }.distinct()

    /** Grouped by kind in the order the server lists the kinds; strongest first inside a group. */
    fun grouped(items: List<Interest>, kinds: List<InterestKind>): List<Pair<String, List<Interest>>> {
        val order = kinds.map { it.key }
        return items.groupBy { it.kind }
            .toList()
            .sortedBy { (k, _) -> order.indexOf(k).let { if (it < 0) Int.MAX_VALUE else it } }
            .map { (k, v) -> k to v.sortedWith(compareByDescending<Interest> { it.strength }.thenBy { it.name.lowercase() }) }
    }

    fun muted(i: Interest) = i.status == "muted"

    /** Days for `POST /interests/{id}/mute` so the interest is quiet through [until] (the server counts today as day 1). */
    fun muteDays(until: LocalDate, today: LocalDate): Int? =
        (ChronoUnit.DAYS.between(today, until) + 1).toInt().takeIf { it in 1..365 }

    /** The text shown for a For you / My day item: masked unless the user revealed it. */
    fun shownTitle(title: String, fullTitle: String?, spoiler: Boolean, revealed: Boolean): String =
        if (spoiler && !revealed) title else fullTitle ?: title

    fun hidden(spoiler: Boolean, revealed: Boolean) = spoiler && !revealed
}

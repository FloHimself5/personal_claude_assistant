package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate

/** Learning (`/learn/...`, `features.learning`): models, parsing and the pure session / goal logic. */

private fun JSONObject.s(key: String): String = if (isNull(key)) "" else optString(key)

private fun JSONObject.strings(key: String): List<String> =
    optJSONArray(key)?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty()

data class LearnStreak(val current: Int, val best: Int, val freezes: Int)

data class LearnCard(val id: Int, val front: String, val back: String, val example: String, val tags: List<String>)

data class LearnNewItem(val kind: String, val front: String, val back: String, val example: String, val id: Int?)

data class LearnSettings(
    val language: String = "fr",
    val dailyGoalMin: Int = 10,
    val surfaces: Set<String> = emptySet(),
    val frenchDays: Set<String> = emptySet(),
    val fullSwitch: Boolean = false,
    val rescueSwitch: Boolean = false,
    val rescueActive: Boolean = false,
    /** Translation shown first in the vocabulary list: "en" or "de". */
    val baseLanguage: String = "de",
)

data class LearnToday(
    val streak: LearnStreak,
    val due: Int,
    val goalMin: Int,
    val minutesToday: Double,
    val goalProgress: Double,
    val level: String,
    /** False until a placement saved levels; the app then offers "Find my level". */
    val placed: Boolean,
    val cards: List<LearnCard>,
    val newItem: LearnNewItem?,
    val settings: LearnSettings?,
)

data class ActivityDay(val day: String, val minutes: Double, val intensity: Int)

data class LearnWeek(val minutes: Double, val sessions: Int, val xp: Int, val newWords: Int, val reviews: Int, val recallPct: Int?)

data class LearnProgress(
    val streak: LearnStreak,
    val activity: List<ActivityDay>,
    val levels: Map<String, String>,
    val forecast: List<Pair<String, Int>>,
    val week: LearnWeek,
)

data class ReviewResult(val xp: Int, val streak: Int, val goalProgress: Double, val dueLeft: Int)

/** One word of the vocabulary list (`GET /learn/vocab`); [status] is new, learning, known or due. */
data class VocabCard(
    val id: Int,
    val front: String,
    val en: String,
    val de: String,
    val example: String,
    val source: String,
    val tags: List<String>,
    val status: String,
    val reviews: Int,
)

data class VocabPage(
    val cards: List<VocabCard>,
    val total: Int,
    val statusCounts: Map<String, Int>,
    val sourceCounts: Map<String, Int>,
)

object LearnParse {
    private fun counts(o: JSONObject?): Map<String, Int> = o?.keys()?.asSequence()?.associateWith { o.optInt(it) }.orEmpty()

    fun vocab(o: JSONObject): VocabPage {
        val a = o.optJSONArray("cards")
        val c = o.optJSONObject("counts")
        return VocabPage(
            cards = (0 until (a?.length() ?: 0)).mapNotNull { i ->
                a!!.optJSONObject(i)?.let {
                    VocabCard(it.optInt("id"), it.s("front"), it.s("en"), it.s("de").ifEmpty { it.s("back") }, it.s("example"), it.s("source"), it.strings("tags"), it.s("status"), it.optInt("reviews"))
                }
            },
            total = o.optInt("total"),
            statusCounts = counts(c?.optJSONObject("status")),
            sourceCounts = counts(c?.optJSONObject("source")),
        )
    }

    fun streak(o: JSONObject?) = LearnStreak(o?.optInt("current") ?: 0, o?.optInt("best") ?: 0, o?.optInt("freezes") ?: 0)

    fun settings(o: JSONObject) = LearnSettings(
        language = o.s("language").ifEmpty { "fr" },
        dailyGoalMin = o.optInt("daily_goal_min", 10),
        surfaces = o.strings("surfaces").toSet(),
        frenchDays = o.strings("french_days").map { it.lowercase() }.toSet(),
        fullSwitch = o.optBoolean("full_switch"),
        rescueSwitch = o.optBoolean("rescue_switch"),
        rescueActive = o.optBoolean("rescue_active"),
        baseLanguage = o.s("base_language").ifEmpty { "de" },
    )

    fun today(o: JSONObject): LearnToday {
        val cards = o.optJSONArray("cards")
        return LearnToday(
            streak = streak(o.optJSONObject("streak")),
            due = o.optInt("due"),
            goalMin = o.optInt("goal_min", 10),
            minutesToday = o.optDouble("minutes_today", 0.0),
            goalProgress = o.optDouble("goal_progress", 0.0),
            level = o.s("level").ifEmpty { "A1" },
            placed = o.optBoolean("placed", true), // an older server has no flag: do not nag
            cards = (0 until (cards?.length() ?: 0)).mapNotNull { i ->
                cards!!.optJSONObject(i)?.let { LearnCard(it.optInt("id"), it.s("front"), it.s("back"), it.s("example"), it.strings("tags")) }
            },
            newItem = o.optJSONObject("new_item")?.let {
                LearnNewItem(it.s("kind"), it.s("front"), it.s("back"), it.s("example"), if (it.has("id") && !it.isNull("id")) it.optInt("id") else null)
            },
            settings = o.optJSONObject("immersion")?.let(::settings),
        )
    }

    fun progress(o: JSONObject): LearnProgress {
        val act = o.optJSONArray("activity")
        val fc = o.optJSONArray("due_forecast")
        val lv = o.optJSONObject("levels")
        val w = o.optJSONObject("week")
        return LearnProgress(
            streak = streak(o.optJSONObject("streak")),
            activity = (0 until (act?.length() ?: 0)).mapNotNull { i ->
                act!!.optJSONObject(i)?.let { ActivityDay(it.s("day"), it.optDouble("minutes"), it.optInt("intensity")) }
            },
            levels = lv?.keys()?.asSequence()?.associateWith { lv.optString(it) }.orEmpty(),
            forecast = (0 until (fc?.length() ?: 0)).mapNotNull { i -> fc!!.optJSONObject(i)?.let { it.s("day") to it.optInt("due") } },
            week = LearnWeek(
                w?.optDouble("minutes") ?: 0.0,
                w?.optInt("sessions") ?: 0,
                w?.optInt("xp") ?: 0,
                w?.optInt("new_words") ?: 0,
                w?.optInt("reviews") ?: 0,
                if (w == null || w.isNull("recall_pct")) null else w.optInt("recall_pct"),
            ),
        )
    }

    fun review(o: JSONObject) = ReviewResult(o.optInt("xp"), o.optInt("streak"), o.optDouble("goal_progress"), o.optInt("due_left"))
}

/** Rating buttons of the review (the API's 1-4 scale). */
object Rating {
    const val AGAIN = 1
    const val HARD = 2
    const val GOOD = 3
    const val EASY = 4
    val ALL = listOf(AGAIN to "Again", HARD to "Hard", GOOD to "Good", EASY to "Easy")
}

enum class SessionPhase { REVIEW, NEW_ITEM, DONE }

/** One learning session (pure state): flip the card, rate it, then the new item, then the summary. */
data class LearnSession(
    val queue: List<LearnCard>,
    val newItem: LearnNewItem?,
    val startStreak: Int,
    val index: Int = 0,
    val flipped: Boolean = false,
    val rated: List<Pair<LearnCard, Int>> = emptyList(),
    val xp: Int = 0,
    val streak: Int = startStreak,
    val newDone: Boolean = false,
) {
    val phase: SessionPhase
        get() = when {
            index < queue.size -> SessionPhase.REVIEW
            newItem != null && !newDone -> SessionPhase.NEW_ITEM
            else -> SessionPhase.DONE
        }
    val current: LearnCard? get() = queue.getOrNull(index)

    /** Share of the review cards done (1 when there are none). */
    val progress: Float get() = if (queue.isEmpty()) 1f else index.toFloat() / queue.size

    val mistakes: List<LearnCard> get() = rated.filter { it.second == Rating.AGAIN }.map { it.first }

    /** Streak days gained by this session (0 when it already counted today). */
    val streakGain: Int get() = (streak - startStreak).coerceAtLeast(0)

    fun flip() = if (phase == SessionPhase.REVIEW) copy(flipped = true) else this

    /** Rates the current card (only after the flip); [result] is the server's answer, null when the POST failed. */
    fun rate(rating: Int, result: ReviewResult?): LearnSession {
        val c = current ?: return this
        if (!flipped || rating !in 1..4) return this
        return copy(
            index = index + 1,
            flipped = false,
            rated = rated + (c to rating),
            xp = xp + (result?.xp ?: 0),
            streak = result?.streak ?: streak,
        )
    }

    fun finishNew(result: ReviewResult? = null) =
        copy(newDone = true, xp = xp + (result?.xp ?: 0), streak = result?.streak ?: streak)

    companion object {
        /** With [maxCards] a short session: the other cards stay due, and a full one leaves the new item for next time. */
        fun start(t: LearnToday, maxCards: Int = Int.MAX_VALUE) =
            LearnSession(t.cards.take(maxCards), t.newItem.takeIf { t.cards.size < maxCards }, t.streak.current)
    }
}

/** Vocabulary list filters and labels (German UI). */
object VocabLogic {
    val STATUSES = listOf("new" to R.string.ui_vs_new, "learning" to R.string.ui_vs_learning, "known" to R.string.ui_vs_known, "due" to R.string.ui_vs_due)
    val SOURCES = listOf("lesson" to R.string.ui_vsrc_lesson, "life" to R.string.ui_vsrc_life, "mistake" to R.string.ui_vsrc_mistake)
    const val PAGE = 100

    fun statusLabel(s: String, str: Strings) = STATUSES.firstOrNull { it.first == s }?.let { str.get(it.second) } ?: s

    /** "Alle" chip count: every card under the current search and source filter. */
    fun allCount(p: VocabPage?) = p?.statusCounts?.values?.sum() ?: 0

    /** `GET /learn/vocab` query string (empty values are left out). */
    fun query(q: String, status: String?, source: String?, offset: Int): String = buildList {
        if (q.isNotBlank()) add("q=" + java.net.URLEncoder.encode(q.trim(), "UTF-8"))
        if (status != null) add("status=$status")
        if (source != null) add("source=$source")
        add("limit=$PAGE")
        add("offset=$offset")
    }.joinToString("&")

    fun toggle(sel: Set<Int>, id: Int): Set<Int> = if (id in sel) sel - id else sel + id

    val LANGS = listOf("en" to "EN", "de" to "DE")

    /** Translation under the French word: the base language first (a missing English gloss falls back to German). */
    fun primary(c: VocabCard, base: String) = (if (base == "en") c.en else c.de).ifEmpty { c.de.ifEmpty { c.en } }

    /** The other language, small and grey; empty when there is none or it equals the primary. */
    fun secondary(c: VocabCard, base: String): String {
        val other = if (base == "en") c.de else c.en
        return if (other == primary(c, base)) "" else other
    }

    fun sourceLabel(s: String, str: Strings) = SOURCES.firstOrNull { it.first == s }?.let { str.get(it.second) } ?: s

    fun practiceLabel(n: Int, str: Strings) = str.get(R.string.ui_vocab_practice, n)
}

object LearnLogic {
    /** A day counts for the streak from this many minutes (server rule). */
    const val STREAK_MINUTES = 5.0
    val DAYS = listOf("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    val SURFACES = listOf("chat", "briefing", "notifications", "widgets", "voice")
    val GOALS = listOf(5, 10, 20)
    val SKILLS = listOf("read", "listen", "speak", "write")

    /** Goal ring fill 0..100 from the server's progress (or minutes when it sends none). */
    fun goalPct(t: LearnToday): Int {
        val p = if (t.goalProgress > 0) t.goalProgress else if (t.goalMin > 0) t.minutesToday / t.goalMin else 0.0
        return Math.round(p.coerceIn(0.0, 1.0) * 100).toInt()
    }

    fun goalLabel(t: LearnToday, s: Strings) = s.get(R.string.ui_learn_goal_label, t.minutesToday.toInt(), t.goalMin)

    fun streakAtRisk(t: LearnToday) = t.streak.current > 0 && t.minutesToday < STREAK_MINUTES

    /** The Today-tab card shows when cards are due or the streak is at risk. */
    fun showCard(t: LearnToday?) = t != null && (t.due > 0 || streakAtRisk(t))

    fun cardText(t: LearnToday, s: Strings): String = buildList {
        if (t.due > 0) add(s.get(R.string.ui_learn_cards_due, t.due))
        if (streakAtRisk(t)) add(s.get(R.string.ui_learn_streak_risk, t.streak.current))
    }.joinToString(" · ")

    fun streakLine(s: LearnStreak) = "🔥 ${s.current}" + if (s.freezes > 0) " · ❄️ ${s.freezes}" else ""

    fun startLabel(t: LearnToday, s: Strings): String = when {
        t.due > 0 && t.newItem != null -> s.get(R.string.ui_learn_start_due_new, t.due)
        t.due > 0 -> s.get(R.string.ui_learn_start_due, t.due)
        t.newItem != null -> s.get(R.string.ui_learn_start_new)
        else -> s.get(R.string.ui_learn_nothing_due)
    }

    /** A "5 min" session: about 30 s per card. */
    const val FIVE_MIN_CARDS = 10

    fun canStart(t: LearnToday) = t.cards.isNotEmpty() || t.newItem != null

    /** Seconds spent on a card, as the server counts them (1..120). */
    fun seconds(shownAtMs: Long, nowMs: Long) = ((nowMs - shownAtMs) / 1000).toInt().coerceIn(1, 120)

    /** The activity map as columns of 7 days (Monday first); the first column is padded with nulls. */
    fun activityWeeks(days: List<ActivityDay>): List<List<ActivityDay?>> {
        if (days.isEmpty()) return emptyList()
        val lead = runCatching { LocalDate.parse(days.first().day).dayOfWeek.value - 1 }.getOrDefault(0)
        val cells = List<ActivityDay?>(lead) { null } + days
        return cells.chunked(7)
    }

    /** Bar heights 0..1 of the due forecast (the tallest bar = 1; at least a stub for non-zero). */
    fun barFractions(due: List<Int>): List<Float> {
        val max = due.maxOrNull()?.takeIf { it > 0 } ?: return due.map { 0f }
        return due.map { if (it == 0) 0f else (it.toFloat() / max).coerceAtLeast(0.08f) }
    }

    /** Short weekday of an ISO day ("Mon"), "?" when unparsable. */
    fun weekday(iso: String, locale: java.util.Locale = java.util.Locale.ENGLISH): String = runCatching {
        LocalDate.parse(iso).dayOfWeek.getDisplayName(java.time.format.TextStyle.SHORT, locale)
    }.getOrDefault("?")

    /** `POST /learn/settings` body: only what differs from [old]. */
    fun settingsPatch(old: LearnSettings, new: LearnSettings): JSONObject {
        val o = JSONObject()
        if (new.surfaces != old.surfaces) o.put("surfaces", JSONArray(SURFACES.filter { it in new.surfaces }))
        if (new.frenchDays != old.frenchDays) o.put("french_days", JSONArray(DAYS.filter { it in new.frenchDays }))
        if (new.fullSwitch != old.fullSwitch) o.put("full_switch", new.fullSwitch)
        if (new.rescueSwitch != old.rescueSwitch) o.put("rescue_switch", new.rescueSwitch)
        if (new.baseLanguage != old.baseLanguage) o.put("base_language", new.baseLanguage)
        if (new.dailyGoalMin != old.dailyGoalMin) o.put("daily_goal_min", new.dailyGoalMin)
        return o
    }

    fun toggle(set: Set<String>, item: String): Set<String> = if (item in set) set - item else set + item

    /** What the "Ask Jarvis" fallback of a new item sends (no gloss from the API). */
    fun askAboutWord(front: String) = "Erkläre mir das französische Wort/den Satz „$front“ kurz mit Beispiel."

    const val PLACEMENT_PROMPT = "/learn start"
}

/** Widget texts (pure). */
object LearnWidgetLogic {
    fun parse(json: String): LearnToday = LearnParse.today(JSONObject(json))

    fun title(t: LearnToday) = LearnLogic.streakLine(t.streak)

    fun detail(t: LearnToday, s: Strings) = when {
        t.due > 0 -> s.get(R.string.w_learn_due, t.due, LearnLogic.goalPct(t))
        LearnLogic.goalPct(t) >= 100 -> s.get(R.string.w_learn_goal_reached)
        else -> s.get(R.string.w_learn_goal_today, LearnLogic.goalLabel(t, s))
    }

    const val ACTION = "▶ 5 min"

    /** The next due words (front side) to show on the widget: up to [max] (2-3), blanks and repeats skipped. */
    fun words(t: LearnToday, max: Int = 3): List<String> =
        t.cards.map { it.front.trim() }.filter { it.isNotEmpty() }.distinct().take(max.coerceIn(2, 3))

    fun wordsLine(t: LearnToday, max: Int = 3): String = words(t, max).joinToString(" · ")
}

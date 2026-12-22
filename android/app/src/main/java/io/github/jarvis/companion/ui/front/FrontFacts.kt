package io.github.jarvis.companion.ui.front

import io.github.jarvis.companion.data.KitchenParse
import io.github.jarvis.companion.data.ListsLogic
import io.github.jarvis.companion.data.MailLogic
import io.github.jarvis.companion.data.MealPlanParse
import io.github.jarvis.companion.data.MoneyParse
import io.github.jarvis.companion.data.TodayData
import io.github.jarvis.companion.data.TrainingHomeLogic
import io.github.jarvis.companion.data.WorkoutParse
import io.github.jarvis.companion.data.parseHome
import io.github.jarvis.companion.data.parseToday
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections
import org.json.JSONArray
import org.json.JSONObject

/**
 * What the front page asks the server for: one small request each, never all at once. [ttlMs]: how long an answer counts
 * as fresh; [feature]: the `/status` switch; [cacheKey]: where the reduced answer is kept on the phone (counts and names
 * only; mail is reduced to one number before it is stored).
 */
enum class FrontSource(val path: String, val feature: String, val cacheKey: String, val ttlMs: Long) {
    TODAY("/today", "today", "today", 60_000),
    KITCHEN("/kitchen/shopping", "kitchen", "front/kitchen", 60_000),
    MEAL("/kitchen/mealplan", "mealplan", "front/meal", 15 * 60_000),
    POST("/mail", "mail", "front/post", 2 * 60_000),
    HOME("/home", "home", "front/home", 30_000),
    TRAINING("/workouts/state", "workouts", "front/training", 10 * 60_000),
    MONEY("/money/summary", "expenses", "front/money", 5 * 60_000),
    LISTS("/lists", "lists", "front/lists", 2 * 60_000),
}

/** Tonight's planned dinner: [missing] are the ingredients that are not in stock. */
data class MealFact(val date: String, val title: String, val missing: List<String>)

/** The balance: [cents] above zero is owed to the user by [partner], below zero the user owes. */
data class MoneyFact(val cents: Long, val currency: String, val partner: String)

/** The next workout type and when it was last done (local ISO date, null = never). */
data class TrainingFact(val next: String, val lastDone: String?)

/** Everything the tiles and his line are made of; null = not known yet. */
data class FrontFacts(
    val today: TodayData? = null,
    val shopping: Int? = null,
    val meal: MealFact? = null,
    val replies: Int? = null,
    /** Names of the rooms and lamps that are on. */
    val lit: List<String>? = null,
    val training: TrainingFact? = null,
    val money: MoneyFact? = null,
    /** Names of the lists that still have open items. */
    val lists: List<String>? = null,
)

/** Which sources a tile needs, how answers are reduced for the phone's store, and how they are read back. Pure. */
object FrontParse {
    /** The sources behind a tile; empty for sections that have no figure of their own. */
    fun sources(tile: String): List<FrontSource> = when (tile) {
        Sections.TODAY -> listOf(FrontSource.TODAY)
        MorePage.KITCHEN -> listOf(FrontSource.KITCHEN, FrontSource.MEAL)
        Sections.POST -> listOf(FrontSource.POST)
        Sections.HOME -> listOf(FrontSource.HOME)
        Sections.TRAINING -> listOf(FrontSource.TRAINING)
        Sections.MONEY -> listOf(FrontSource.MONEY)
        MorePage.LISTS -> listOf(FrontSource.LISTS)
        else -> emptyList()
    }

    /** What to load for [tiles] on this server: `/today` always (his line and the weather need it), nothing that is off. */
    fun wanted(tiles: List<String>, features: Map<String, Boolean>): List<FrontSource> =
        (listOf(FrontSource.TODAY) + tiles.flatMap(::sources)).distinct().filter { features[it.feature] == true }

    /** Server answer -> what is stored. [today] is the local ISO date (tonight's meal). */
    fun reduce(source: FrontSource, raw: String, today: String): String {
        if (source == FrontSource.TODAY) return raw // the same copy My day keeps
        val o = JSONObject(raw)
        val out = JSONObject()
        when (source) {
            FrontSource.TODAY -> Unit
            FrontSource.KITCHEN -> out.put("n", KitchenParse.shopping(o).size)
            FrontSource.MEAL -> MealPlanParse.result(o).plan?.takeIf { it.accepted }?.days
                ?.firstOrNull { it.date == today && it.kind == "recipe" && !it.cooked && it.recipe != null }?.let { d ->
                    out.put("date", d.date).put("title", d.recipe!!.title).put("missing", JSONArray(d.missing.map { it.name }))
                }
            FrontSource.POST -> out.put("n", MailLogic.parseOverview(o).counts[MailLogic.REPLY] ?: 0)
            FrontSource.HOME -> out.put("on", JSONArray(lit(o)))
            FrontSource.TRAINING -> TrainingHomeLogic.suggest(WorkoutParse.state(o).templates)?.let {
                out.put("next", it.name).put("last", it.lastDone ?: JSONObject.NULL)
            }
            FrontSource.MONEY -> MoneyParse.summary(o).let {
                out.put("cents", it.youCents).put("currency", it.currency).put("partner", it.partner?.name.orEmpty())
            }
            FrontSource.LISTS -> out.put("open", JSONArray(ListsLogic.parseSummaries(o.optJSONArray("lists")).filter { !it.archived && it.open > 0 }.map { it.name }))
        }
        return out.toString()
    }

    /** Rooms with light on, then single lamps and light plugs. Zones and aliases repeat rooms, so they do not count. */
    private fun lit(o: JSONObject): List<String> {
        val h = parseHome(o)
        val extra = o.optJSONArray("extra_lights")
        val extraOn = (0 until (extra?.length() ?: 0)).mapNotNull { extra!!.optJSONObject(it) }.filter { it.optBoolean("on") }.map { it.optString("name") }
        return (h.groups.filter { it.kind == "room" && it.on }.map { it.name } + h.otherLights.filter { it.on }.map { it.name } + extraOn).distinct()
    }

    /** Lays one stored answer over [facts]; an unreadable one changes nothing. */
    fun apply(facts: FrontFacts, source: FrontSource, stored: String): FrontFacts = runCatching {
        val o = JSONObject(stored)
        when (source) {
            FrontSource.TODAY -> facts.copy(today = parseToday(o))
            FrontSource.KITCHEN -> facts.copy(shopping = o.getInt("n"))
            FrontSource.MEAL -> facts.copy(meal = if (o.has("title")) MealFact(o.getString("date"), o.getString("title"), strings(o.optJSONArray("missing"))) else null)
            FrontSource.POST -> facts.copy(replies = o.getInt("n"))
            FrontSource.HOME -> facts.copy(lit = strings(o.getJSONArray("on")))
            FrontSource.TRAINING -> facts.copy(training = TrainingFact(o.optString("next"), if (o.isNull("last")) null else o.optString("last").ifEmpty { null }))
            FrontSource.MONEY -> facts.copy(money = MoneyFact(o.getLong("cents"), o.optString("currency", "EUR"), o.optString("partner")))
            FrontSource.LISTS -> facts.copy(lists = strings(o.getJSONArray("open")))
        }
    }.getOrDefault(facts)

    private fun strings(a: JSONArray?): List<String> = (0 until (a?.length() ?: 0)).map { a!!.optString(it) }.filter { it.isNotBlank() }
}

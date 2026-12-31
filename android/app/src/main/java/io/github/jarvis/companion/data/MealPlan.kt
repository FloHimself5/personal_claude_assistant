package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate

/** One recipe of the plan (`/kitchen/mealplan`, `features.mealplan`). */
data class MealRecipe(val id: Int, val title: String, val timeMin: Int?, val servings: Int)

data class MealMissing(val name: String, val qty: Double?, val unit: String, val days: List<String> = emptyList(), val onList: Boolean = false)

/** One evening: [kind] recipe | leftovers | out | free; [cook] admin | partner | together | out; [partner] null | asked | yes | no | away. */
data class MealDay(
    val date: String,
    val weekday: String,
    val kind: String,
    val recipe: MealRecipe?,
    val cook: String,
    val cookName: String,
    val quick: Boolean,
    val reasons: List<String>,
    val partner: String?,
    val cooked: Boolean,
    val leftoversOf: String?,
    val servings: Int?,
    val missing: List<MealMissing>,
    /** Ingredients a similar stocked product stands in for (want -> have); older servers send none. */
    val similar: List<MealSimilar> = emptyList(),
    /** Other dinners planned for this evening (two plans were merged); they stay until somebody chooses. */
    val options: List<MealOption> = emptyList(),
)

/** The other dinner of an evening both planned: [kind] and [title] like the day's own, [by] = who planned it. */
data class MealOption(val id: String, val kind: String, val title: String, val by: String)

data class MealSimilar(val want: String, val have: String)

data class MealBudget(val estimateEur: Double, val priced: Int, val unpriced: Int, val limitEur: Double?)

data class MealPlan(
    val week: String,
    val end: String,
    val status: String,
    val days: List<MealDay>,
    val missing: List<MealMissing>,
    val missingOpen: Int,
    val budget: MealBudget?,
    val shortBy: Int,
    val hint: String?,
    val partner: String?,
    val canAsk: Boolean,
    val asksLeft: Int,
) {
    val accepted: Boolean get() = status == "accepted"
}

/** A swap candidate for one day (`/kitchen/mealplan/days/<date>/alternatives`). */
data class MealAlternative(val recipe: MealRecipe, val missingCount: Int, val reasons: List<String>, val untracked: Int = 0)

/** A plan response: [plan] null = none yet; [hint] = "add recipes" when there were too few; [text] = a short result line. */
data class MealPlanResult(val plan: MealPlan?, val hint: String? = null, val text: String? = null, val added: List<String> = emptyList())

private fun JSONObject.s(key: String) = if (isNull(key)) "" else optString(key, "")
private fun JSONObject.sOrNull(key: String) = if (!has(key) || isNull(key)) null else optString(key).ifEmpty { null }
private fun JSONObject.dOrNull(key: String): Double? = if (!has(key) || isNull(key)) null else optDouble(key).takeIf { !it.isNaN() }
private fun JSONObject.iOrNull(key: String): Int? = if (!has(key) || isNull(key)) null else optInt(key)
private inline fun <T> JSONArray?.each(f: (JSONObject) -> T): List<T> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it)?.let(f) }
private fun JSONArray?.texts(): List<String> = if (this == null) emptyList() else (0 until length()).map { optString(it) }

object MealPlanParse {
    private fun recipe(o: JSONObject?) = o?.let { MealRecipe(it.optInt("id"), it.s("title"), it.iOrNull("time_min"), it.optInt("servings", 2)) }

    private fun missing(o: JSONObject) = MealMissing(o.s("name"), o.dOrNull("qty"), o.s("unit"), o.optJSONArray("days").texts(), o.optBoolean("on_list"))

    fun day(o: JSONObject) = MealDay(
        date = o.s("date"),
        weekday = o.s("weekday"),
        kind = o.s("kind").ifEmpty { "free" },
        recipe = recipe(o.optJSONObject("recipe")),
        cook = o.s("cook").ifEmpty { "admin" },
        cookName = o.s("cook_name"),
        quick = o.optBoolean("quick"),
        reasons = o.optJSONArray("reasons").texts(),
        partner = o.sOrNull("partner"),
        cooked = o.optBoolean("cooked"),
        leftoversOf = o.sOrNull("leftovers_of"),
        servings = o.iOrNull("servings"),
        missing = o.optJSONArray("missing").each(::missing),
        similar = o.optJSONArray("similar").each { MealSimilar(it.s("want"), it.s("have")) },
        options = o.optJSONArray("options").each { MealOption(it.s("id"), it.s("kind"), it.s("title"), it.s("by")) }.filter { it.id.isNotEmpty() },
    )

    fun plan(o: JSONObject?): MealPlan? {
        if (o == null) return null
        val b = o.optJSONObject("budget")
        return MealPlan(
            week = o.s("week"),
            end = o.s("end"),
            status = o.s("status"),
            days = o.optJSONArray("days").each(::day),
            missing = o.optJSONArray("missing").each(::missing),
            missingOpen = o.optInt("missing_open"),
            budget = b?.let { MealBudget(it.optDouble("estimate_eur", 0.0), it.optInt("priced"), it.optInt("unpriced"), it.dOrNull("limit_eur")) },
            shortBy = o.optInt("short_by"),
            hint = o.sOrNull("hint"),
            partner = o.sOrNull("partner"),
            canAsk = o.optBoolean("can_ask"),
            asksLeft = o.optInt("asks_left"),
        )
    }

    fun result(o: JSONObject) = MealPlanResult(
        plan = if (o.isNull("plan")) null else plan(o.optJSONObject("plan")),
        hint = o.sOrNull("hint"),
        text = o.sOrNull("text"),
        added = o.optJSONArray("added").texts(),
    )

    fun alternatives(o: JSONObject): List<MealAlternative> = o.optJSONArray("alternatives").each {
        MealAlternative(recipe(it.optJSONObject("recipe")) ?: MealRecipe(0, "", null, 2), it.optInt("missing_count"), it.optJSONArray("reasons").texts(), it.optInt("untracked_count"))
    }.filter { it.recipe.id > 0 }
}

/** Pure rules of the Week view (unit tested). */
object MealPlanLogic {
    val WEEKDAYS = listOf("mon", "tue", "wed", "thu", "fri", "sat", "sun")

    /** "14.–20.12." (or "29.12.–4.1." across months). */
    fun range(week: String, end: String): String {
        val a = runCatching { LocalDate.parse(week) }.getOrNull() ?: return ""
        val b = runCatching { LocalDate.parse(end) }.getOrNull() ?: return ""
        return if (a.month == b.month) "${a.dayOfMonth}.–${b.dayOfMonth}.${b.monthValue}." else "${a.dayOfMonth}.${a.monthValue}.–${b.dayOfMonth}.${b.monthValue}."
    }

    /** Cooks offered in the day sheet: the partner only when there is one. */
    fun cookOptions(hasPartner: Boolean): List<String> =
        if (hasPartner) listOf("admin", "partner", "together", "out") else listOf("admin", "out")

    fun isPast(day: MealDay, today: LocalDate): Boolean = runCatching { LocalDate.parse(day.date).isBefore(today) }.getOrDefault(false)

    fun isToday(day: MealDay, today: LocalDate): Boolean = day.date == today.toString()

    /** A day can still be changed: not past and not cooked. */
    fun editable(day: MealDay, today: LocalDate): Boolean = !day.cooked && !isPast(day, today)

    /** Days [day] can swap with: other editable days. */
    fun swapTargets(plan: MealPlan, day: MealDay, today: LocalDate): List<MealDay> =
        plan.days.filter { it.date != day.date && editable(it, today) }

    /** "Mark cooked" only for a recipe day that is today or past and not cooked yet. */
    fun canMarkCooked(day: MealDay, today: LocalDate): Boolean =
        day.kind == "recipe" && day.recipe != null && !day.cooked && !runCatching { LocalDate.parse(day.date).isAfter(today) }.getOrDefault(true)

    /** Ask the partner: a recipe day not asked yet, while the week has questions left. */
    fun canAsk(plan: MealPlan, day: MealDay, today: LocalDate): Boolean =
        plan.canAsk && plan.partner != null && day.kind == "recipe" && day.partner == null && editable(day, today)

    /** Compact second line: time, the first reason, missing count (numbers only; labels come from strings). */
    data class Line(val timeMin: Int?, val reason: String?, val missing: Int)

    fun line(day: MealDay): Line = Line(
        timeMin = day.recipe?.timeMin?.takeIf { day.kind == "recipe" },
        reason = day.reasons.firstOrNull()?.takeIf { it.isNotBlank() },
        missing = day.missing.size,
    )

    enum class Budget { NONE, UNDER, OVER, NO_LIMIT }

    fun budget(b: MealBudget?): Budget = when {
        b == null -> Budget.NONE
        b.limitEur == null -> Budget.NO_LIMIT
        b.estimateEur <= b.limitEur -> Budget.UNDER
        else -> Budget.OVER
    }

    /** Missing items that the accept step will put on the list (already listed ones are left out). */
    fun toAdd(plan: MealPlan): List<MealMissing> = plan.missing.filter { !it.onList }

    /** Index of the day to show first: today if it is in the plan, else 0. */
    fun focusIndex(plan: MealPlan, today: LocalDate): Int = plan.days.indexOfFirst { it.date == today.toString() }.coerceAtLeast(0)
}

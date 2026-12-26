package io.github.jarvis.companion

import io.github.jarvis.companion.data.MealBudget
import io.github.jarvis.companion.data.MealPlanLogic
import io.github.jarvis.companion.data.MealPlanParse
import io.github.jarvis.companion.notify.NotifyRules
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class MealPlanTest {
    private fun day(date: String, wd: String, kind: String = "recipe", cooked: Boolean = false) = """
        {"date": "$date", "weekday": "$wd", "kind": "$kind",
         "recipe": ${if (kind == "recipe") """{"id": 7, "title": "Spinach pasta", "time_min": 25, "servings": 2}""" else "null"},
         "cook": "admin", "cook_name": "Alex", "quick": false, "reasons": ["uses up Spinach"], "partner": null,
         "cooked": $cooked, "leftovers_of": null, "servings": null,
         "missing": [{"name": "Feta", "qty": 150, "unit": "g"}], "missing_count": 1}
    """

    private val json = """
        {"plan": {"week": "2026-12-14", "end": "2026-12-20", "status": "proposed",
          "days": [${day("2026-12-14", "mon")}, ${day("2026-12-15", "tue", "leftovers")}, ${day("2026-12-16", "wed", "out")},
                   ${day("2026-12-17", "thu", cooked = true)}],
          "missing": [{"name": "Feta", "qty": 150, "unit": "g", "days": ["2026-12-14"], "on_list": false},
                      {"name": "Milk", "qty": null, "unit": "ml", "days": ["2026-12-17"], "on_list": true}],
          "missing_open": 1, "budget": {"estimate_eur": 14.2, "priced": 1, "unpriced": 0, "limit_eur": 40},
          "short_by": 1, "hint": "1 evening(s) without a fitting recipe: add recipes to fill them.",
          "partner": "Sam", "can_ask": true, "asks_left": 2},
         "cooks": ["admin", "partner", "together", "out"], "added": ["Feta"], "text": "Asked Sam."}
    """

    @Test
    fun parsesThePlan() {
        val r = MealPlanParse.result(JSONObject(json))
        val p = r.plan!!
        assertEquals("2026-12-14", p.week)
        assertEquals(4, p.days.size)
        assertEquals("Spinach pasta", p.days[0].recipe?.title)
        assertEquals(25, p.days[0].recipe?.timeMin)
        assertNull(p.days[1].recipe)
        assertEquals("Alex", p.days[0].cookName)
        assertEquals(1, p.days[0].missing.size)
        assertTrue(p.days[3].cooked)
        assertFalse(p.accepted)
        assertEquals(14.2, p.budget!!.estimateEur, 1e-9)
        assertEquals(listOf("Feta"), r.added)
        assertEquals("Asked Sam.", r.text)
        assertEquals("Sam", p.partner)
        assertTrue(p.missing[1].onList)
        assertNull(p.missing[1].qty)
    }

    @Test
    fun theOtherDinnerOfAnEveningPlannedTwice() {
        val d = JSONObject(day("2026-12-14", "mon"))
        assertTrue(MealPlanParse.day(d).options.isEmpty()) // older servers send none
        d.put("options", org.json.JSONArray("""[{"id": "recipe-5", "kind": "recipe", "title": "Curry", "by": "Sam"}, {"kind": "out"}]"""))
        val o = MealPlanParse.day(d).options.single()
        assertEquals(listOf("recipe-5", "recipe", "Curry", "Sam"), listOf(o.id, o.kind, o.title, o.by))
    }

    @Test
    fun similarStandIns() {
        val p = MealPlanParse.result(JSONObject(json)).plan!!
        assertTrue(p.days[0].similar.isEmpty()) // older servers send none
        val d = MealPlanParse.day(JSONObject("""{"date": "2026-12-14", "kind": "recipe", "missing": [],
            "similar": [{"want": "Soy sauce light", "have": "Soy sauce dark"}]}"""))
        assertEquals("Soy sauce dark", d.similar.single().have)
        assertEquals("Soy sauce light", d.similar.single().want)
    }

    @Test
    fun noPlanAndHint() {
        val r = MealPlanParse.result(JSONObject("""{"plan": null, "hint": "Add a few recipes", "cooks": []}"""))
        assertNull(r.plan)
        assertEquals("Add a few recipes", r.hint)
    }

    @Test
    fun alternatives() {
        val alts = MealPlanParse.alternatives(JSONObject("""{"alternatives": [
            {"recipe": {"id": 3, "title": "Curry", "time_min": 30, "servings": 2}, "missing_count": 0, "reasons": ["everything at home"]},
            {"recipe": null, "missing_count": 1, "reasons": []}]}"""))
        assertEquals(1, alts.size)
        assertEquals("Curry", alts[0].recipe.title)
        assertEquals(0, alts[0].missingCount)
    }

    @Test
    fun rangeLabel() {
        assertEquals("14.–20.12.", MealPlanLogic.range("2026-12-14", "2026-12-20"))
        assertEquals("28.12.–3.1.", MealPlanLogic.range("2026-12-28", "2027-01-03"))
        assertEquals("", MealPlanLogic.range("x", "2027-01-03"))
    }

    @Test
    fun dayRules() {
        val p = MealPlanParse.result(JSONObject(json)).plan!!
        val tue = LocalDate.parse("2026-12-15")
        val (mon, left, out, thu) = p.days
        assertTrue(MealPlanLogic.isPast(mon, tue))
        assertFalse(MealPlanLogic.editable(mon, tue))
        assertTrue(MealPlanLogic.editable(out, tue))
        assertFalse(MealPlanLogic.editable(thu, tue)) // cooked
        assertTrue(MealPlanLogic.isToday(left, tue))
        // swap targets: other editable days only (not past Monday, not cooked Thursday)
        assertEquals(listOf("2026-12-16"), MealPlanLogic.swapTargets(p, left, tue).map { it.date })
        // cooked: a recipe day today or earlier, not cooked yet
        assertTrue(MealPlanLogic.canMarkCooked(mon, tue))
        assertFalse(MealPlanLogic.canMarkCooked(thu, tue))
        assertFalse(MealPlanLogic.canMarkCooked(left, tue))
        // ask: recipe day, editable, not asked
        assertFalse(MealPlanLogic.canAsk(p, mon, tue))
        val later = LocalDate.parse("2026-12-13")
        assertTrue(MealPlanLogic.canAsk(p, mon, later))
        assertFalse(MealPlanLogic.canAsk(p.copy(canAsk = false), mon, later))
        assertFalse(MealPlanLogic.canAsk(p, mon.copy(partner = "asked"), later))
        assertEquals(1, MealPlanLogic.focusIndex(p, tue))
        assertEquals(0, MealPlanLogic.focusIndex(p, LocalDate.parse("2027-01-01")))
    }

    @Test
    fun lineCooksBudgetAndToAdd() {
        val p = MealPlanParse.result(JSONObject(json)).plan!!
        val l = MealPlanLogic.line(p.days[0])
        assertEquals(25, l.timeMin)
        assertEquals("uses up Spinach", l.reason)
        assertEquals(1, l.missing)
        assertNull(MealPlanLogic.line(p.days[1]).timeMin) // leftovers: no recipe time
        assertEquals(listOf("admin", "partner", "together", "out"), MealPlanLogic.cookOptions(true))
        assertEquals(listOf("admin", "out"), MealPlanLogic.cookOptions(false))
        assertEquals(MealPlanLogic.Budget.UNDER, MealPlanLogic.budget(p.budget))
        assertEquals(MealPlanLogic.Budget.OVER, MealPlanLogic.budget(MealBudget(50.0, 2, 0, 40.0)))
        assertEquals(MealPlanLogic.Budget.NO_LIMIT, MealPlanLogic.budget(MealBudget(5.0, 1, 0, null)))
        assertEquals(MealPlanLogic.Budget.NONE, MealPlanLogic.budget(null))
        assertEquals(listOf("Feta"), MealPlanLogic.toAdd(p).map { it.name }) // Milk is on the list already
    }

    @Test
    fun notificationOpensTheWeek() {
        assertEquals("mealplan", NotifyRules.goToName(NotifyRules.routeOf("mealplan")))
    }
}

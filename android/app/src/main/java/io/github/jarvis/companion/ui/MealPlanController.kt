package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.MealAlternative
import io.github.jarvis.companion.data.MealPlan
import io.github.jarvis.companion.data.MealPlanResult
import io.github.jarvis.companion.data.Strings
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

data class MealPlanUi(
    val plan: MealPlan? = null,
    val loaded: Boolean = false,
    val loading: Boolean = false,
    /** "Add recipes" when there are too few to plan a week (nothing is invented). */
    val hint: String? = null,
    val notice: String? = null,
    /** The day open in the detail sheet (its date). */
    val open: String? = null,
    val alternatives: List<MealAlternative> = emptyList(),
    val alternativesLoading: Boolean = false,
    /** The accept sheet (missing items checklist) is shown. */
    val accepting: Boolean = false,
    val busy: Boolean = false,
)

/** Kitchen → Week: the meal plan (`/kitchen/mealplan`). [onShopping] reloads the shopping list after items were added. */
class MealPlanController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val str: Strings,
    private val onError: (Exception) -> Unit,
    private val onShopping: () -> Unit = {},
    private val onStock: () -> Unit = {},
    /** The live refresh waits while a change of this phone is on its way. */
    private val live: () -> LiveReload? = { null },
) {
    private val _state = MutableStateFlow(MealPlanUi())
    val state: StateFlow<MealPlanUi> = _state

    /** Counts the changes made here: a plan asked for before one of them must not replace its answer. */
    private var changes = 0

    fun refresh() {
        val a = api() ?: return
        val before = changes
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val r = a.mealPlan()
                _state.update { it.copy(plan = if (changes == before) r.plan else it.plan, loaded = true, loading = false) }
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, loaded = true) }
                onError(e)
            }
        }
    }

    /** The plan as the server has it now, without spinner or error (the other person changed it). */
    suspend fun reloadQuietly() {
        val a = api() ?: return
        val before = changes
        val r = if (_state.value.busy) null else runCatching { a.mealPlan() }.getOrNull() ?: return
        if (r != null && changes == before) _state.update { it.copy(plan = r.plan) }
        else live()?.again("mealplan") // an own change is on its way or crossed this answer: look again after it
    }

    fun propose(regenerate: Boolean = false) = act { a ->
        val r = a.mealPlanPropose(_state.value.plan?.week?.takeIf { regenerate }, regenerate)
        apply(r)
        if (r.plan == null) _state.update { it.copy(hint = r.hint) }
    }

    fun openDay(date: String) {
        _state.update { it.copy(open = date, alternatives = emptyList(), alternativesLoading = true) }
        val a = api() ?: return
        scope.launch {
            val alts = runCatching { a.mealPlanAlternatives(date) }.getOrDefault(emptyList())
            _state.update { s -> if (s.open == date) s.copy(alternatives = alts, alternativesLoading = false) else s }
        }
    }

    fun closeDay() = _state.update { it.copy(open = null, alternatives = emptyList()) }

    fun showAccept(show: Boolean) = _state.update { it.copy(accepting = show) }

    fun dismissNotice() = _state.update { it.copy(notice = null) }

    fun accept(addMissing: Boolean) {
        val week = _state.value.plan?.week ?: return
        act { a ->
            val r = a.mealPlanAccept(week, addMissing)
            apply(r, accepting = false)
            if (r.added.isNotEmpty()) {
                _state.update { it.copy(notice = str.get(R.string.ui_week_added, r.added.size)) }
                onShopping()
            }
        }
    }

    fun addMissing() {
        val week = _state.value.plan?.week ?: return
        act { a ->
            val r = a.mealPlanAddMissing(week)
            apply(r)
            _state.update { it.copy(notice = str.get(R.string.ui_week_added, r.added.size)) }
            onShopping()
        }
    }

    fun swap(date: String) = day(date, JSONObject().put("action", "swap"), reopen = true)

    fun pick(date: String, recipeId: Int) = day(date, JSONObject().put("action", "recipe").put("recipe_id", recipeId), reopen = true)

    fun swapWith(date: String, other: String) = day(date, JSONObject().put("action", "swap_with").put("with", other), close = true)

    fun setCook(date: String, cook: String) = day(date, JSONObject().put("action", "cook").put("cook", cook))

    fun setKind(date: String, kind: String) = day(date, JSONObject().put("action", "kind").put("kind", kind), reopen = true)

    fun cooked(date: String) = day(date, JSONObject().put("action", "cooked")) { onStock() }

    /** Two dinners planned for one evening: take [option], or null to keep the one shown; the others go. */
    fun choose(date: String, option: String?) = day(date, JSONObject().put("action", "choose").put("option", option.orEmpty()))

    fun ask(date: String) = day(date, JSONObject().put("action", "ask"))

    private fun day(date: String, body: JSONObject, reopen: Boolean = false, close: Boolean = false, after: () -> Unit = {}) = act { a ->
        val r = a.mealPlanDay(date, body)
        apply(r)
        r.text?.let { t -> _state.update { it.copy(notice = t) } }
        after()
        if (close) closeDay() else if (reopen) openDay(date)
    }

    private fun apply(r: MealPlanResult, accepting: Boolean = _state.value.accepting) =
        _state.update { it.copy(plan = r.plan ?: it.plan, hint = if (r.plan != null) null else it.hint, accepting = accepting) }

    private fun act(block: suspend (Api) -> Unit) {
        val a = api() ?: return
        if (_state.value.busy) return
        changes++
        _state.update { it.copy(busy = true) }
        scope.launch {
            try {
                live()?.writing { block(a) } ?: block(a)
            } catch (e: Exception) {
                onError(e)
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }
}

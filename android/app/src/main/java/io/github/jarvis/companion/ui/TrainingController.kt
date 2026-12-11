package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ChartMetric
import io.github.jarvis.companion.data.Draft
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.WoExercise
import io.github.jarvis.companion.data.WoHistory
import io.github.jarvis.companion.data.WoListItem
import io.github.jarvis.companion.data.WoSet
import io.github.jarvis.companion.data.WoState
import io.github.jarvis.companion.data.WoSummary
import io.github.jarvis.companion.data.WoWeek
import io.github.jarvis.companion.data.WorkoutLogic
import io.github.jarvis.companion.data.WorkoutParse
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.UUID

data class TrainingSnack(val message: String, val undoSetIds: List<Int> = emptyList(), val nonce: Long = System.nanoTime())

data class TrainingUi(
    val state: WoState? = null,
    val exercises: List<WoExercise> = emptyList(),
    val active: WoSummary? = null,
    /** Exercise ids in the active workout, in order (also planned ones without sets yet). */
    val order: List<Int> = emptyList(),
    val last: Map<Int, List<WoSet>> = emptyMap(),
    val planned: Map<Int, List<Draft>> = emptyMap(),
    val drafts: Map<Int, Draft> = emptyMap(),
    val restEndMs: Long? = null,
    val restTotal: Int = 120,
    val list: List<WoListItem> = emptyList(),
    val weeks: List<WoWeek> = emptyList(),
    val weeksRange: String = "3m",
    val history: WoHistory? = null,
    val historyRange: String = "3m",
    val metric: ChartMetric = ChartMetric.E1RM,
    val detail: WoSummary? = null,
    /** Summary of the workout just finished (the save sheet: template, done). */
    val finished: WoSummary? = null,
    /** Sets that could not be sent yet (no signal in the gym); retried on the next action. */
    val pending: Int = 0,
    val loading: Boolean = false,
    val error: String? = null,
    val snack: TrainingSnack? = null,
) {
    val unit get() = state?.unit ?: "kg"
}

/** Training section state (`/workouts/...`). Rest timer and Health Connect write come in as callbacks. */
class TrainingController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val str: Strings,
    private val onRest: (endMs: Long, seconds: Int) -> Unit = { _, _ -> },
    private val onRestCancel: () -> Unit = {},
    private val onFinished: suspend (WoSummary) -> Boolean = { false },
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val _state = MutableStateFlow(TrainingUi())
    val state: StateFlow<TrainingUi> = _state
    private val queue = ArrayDeque<Pair<Int, JSONObject>>() // (workout id, set body) not yet confirmed
    private var restJob: Job? = null

    private fun fail(e: Exception) = _state.update { it.copy(loading = false, error = e.message ?: "$e") }

    fun clear() {
        queue.clear()
        restJob?.cancel()
        _state.value = TrainingUi()
    }

    fun dismissSnack() = _state.update { it.copy(snack = null) }

    fun dismissError() = _state.update { it.copy(error = null) }

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                flush(a)
                val st = WorkoutParse.state(a.workoutsGet("/state"))
                val ex = if (_state.value.exercises.isEmpty()) WorkoutParse.exercises(a.workoutsGet("/exercises")) else _state.value.exercises
                val list = WorkoutParse.list(a.workoutsGet("/list?limit=20"))
                val weeks = WorkoutParse.weeks(a.workoutsGet("/weeks?range=${_state.value.weeksRange}"))
                _state.update { u ->
                    // after an app restart the template's planned exercises come back from the template itself
                    val tpl = st.active?.templateId?.let { id -> st.templates.firstOrNull { it.id == id } }
                    val planned = if (u.planned.isEmpty() && tpl != null) tpl.items.toMap() else u.planned
                    val order = (u.order + (st.active?.blocks?.map { it.exerciseId } ?: emptyList()) + planned.keys).distinct()
                    u.copy(
                        state = st, exercises = ex, active = st.active, list = list, weeks = weeks, restTotal = st.restSeconds,
                        order = if (st.active == null) emptyList() else order, planned = if (st.active == null) emptyMap() else planned,
                        loading = false, error = null,
                    )
                }
                st.active?.let { w -> _state.value.order.forEach { loadLast(a, it, w.id) } }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    private suspend fun loadLast(a: Api, exerciseId: Int, workoutId: Int) {
        if (exerciseId in _state.value.last) return
        val last = WorkoutParse.lastSets(a.workoutsGet("/exercises/$exerciseId/last?exclude=$workoutId"))
        _state.update { u ->
            val done = u.active?.blocks?.firstOrNull { it.exerciseId == exerciseId }?.sets.orEmpty()
            u.copy(last = u.last + (exerciseId to last), drafts = u.drafts + (exerciseId to (u.drafts[exerciseId] ?: WorkoutLogic.nextDraft(done, last, u.planned[exerciseId].orEmpty()))))
        }
    }

    /** Start a workout (from a template: its exercises are planned with their sets and last time's values). */
    fun start(templateId: Int? = null) {
        val a = api() ?: return
        scope.launch {
            try {
                val body = JSONObject().apply { templateId?.let { put("template_id", it) } }
                val (w, plan) = WorkoutParse.started(a.workoutsPost("/start", body))
                _state.update { u ->
                    u.copy(
                        active = w,
                        order = (w.blocks.map { it.exerciseId } + plan.map { it.first.id }).distinct(),
                        planned = plan.associate { it.first.id to it.second },
                        last = plan.associate { it.first.id to it.third },
                        drafts = plan.associate { (ex, sets, last) -> ex.id to WorkoutLogic.nextDraft(emptyList(), last, sets) },
                        finished = null,
                    )
                }
                w.blocks.forEach { loadLast(a, it.exerciseId, w.id) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun addExercise(exerciseId: Int) {
        val a = api() ?: return
        val w = _state.value.active ?: return
        _state.update { it.copy(order = (it.order + exerciseId).distinct()) }
        scope.launch { runCatching { loadLast(a, exerciseId, w.id) }.onFailure { if (it is Exception) fail(it) } }
    }

    fun removePlanned(exerciseId: Int) = _state.update { u ->
        if (u.active?.blocks?.any { it.exerciseId == exerciseId } == true) u else u.copy(order = u.order - exerciseId)
    }

    fun setDraft(exerciseId: Int, d: Draft) = _state.update { it.copy(drafts = it.drafts + (exerciseId to d)) }

    fun stepWeight(exerciseId: Int, dir: Int) = _state.update { u ->
        val d = u.drafts[exerciseId] ?: Draft()
        u.copy(drafts = u.drafts + (exerciseId to d.copy(weightKg = WorkoutLogic.stepWeight(d.weightKg, u.unit, dir))))
    }

    fun stepReps(exerciseId: Int, dir: Int) = _state.update { u ->
        val d = u.drafts[exerciseId] ?: Draft()
        val next = if (d.seconds != null && d.reps == null) d.copy(seconds = WorkoutLogic.stepSeconds(d.seconds, dir)) else d.copy(reps = WorkoutLogic.stepReps(d.reps, dir))
        u.copy(drafts = u.drafts + (exerciseId to next))
    }

    /** Tick the current row: saves the set (queued when offline) and starts the rest timer. */
    fun tick(exerciseId: Int) {
        val a = api() ?: return
        val u = _state.value
        val w = u.active ?: return
        val d = u.drafts[exerciseId] ?: return
        if (!WorkoutLogic.canTick(d)) return
        val body = WorkoutLogic.setBody(exerciseId, d, UUID.randomUUID().toString())
        startRest()
        scope.launch {
            try {
                flush(a)
                val r = a.workoutsPost("/${w.id}/sets", body)
                val saved = WorkoutParse.sets(r.optJSONArray("sets"))
                afterSave(a, w.id, exerciseId, saved)
            } catch (e: Exception) {
                if (e is io.github.jarvis.companion.data.ApiException && e.code in 400..499) return@launch fail(e)
                queue.addLast(w.id to body)
                _state.update { it.copy(pending = queue.size, snack = TrainingSnack(str.get(R.string.ui_wo_queued))) }
            }
        }
    }

    private suspend fun flush(a: Api) {
        while (queue.isNotEmpty()) {
            val (wid, body) = queue.first()
            a.workoutsPost("/$wid/sets", body) // idempotent by client_id
            queue.removeFirst()
            _state.update { it.copy(pending = queue.size) }
        }
    }

    private suspend fun afterSave(a: Api, workoutId: Int, exerciseId: Int, saved: List<WoSet>) {
        val w = WorkoutParse.summary(a.workoutsGet("/$workoutId"))
        val pr = saved.any { it.pr.isNotEmpty() }
        _state.update { u ->
            val done = w.blocks.firstOrNull { it.exerciseId == exerciseId }?.sets.orEmpty()
            val next = WorkoutLogic.nextDraft(done, u.last[exerciseId].orEmpty(), u.planned[exerciseId].orEmpty())
            u.copy(
                active = w, order = (u.order + exerciseId).distinct(), drafts = u.drafts + (exerciseId to next),
                snack = if (pr) TrainingSnack(str.get(R.string.ui_wo_pr_snack)) else u.snack,
            )
        }
    }

    /** A phrase from the exercise's mic ("3x8 mit 60") through the server's parser; Undo removes it again. */
    fun voice(exerciseId: Int, text: String) {
        val a = api() ?: return
        val w = _state.value.active ?: return
        if (text.isBlank()) return
        scope.launch {
            try {
                val r = a.workoutsPost("/${w.id}/log", JSONObject().put("text", text).put("exercise_id", exerciseId))
                val saved = WorkoutParse.sets(r.optJSONArray("sets"))
                afterSave(a, w.id, exerciseId, saved)
                val d = saved.firstOrNull()?.let(WorkoutLogic::draftOf) ?: Draft()
                val what = "${saved.size}× " + WorkoutLogic.rowText(d, _state.value.unit)
                _state.update { it.copy(snack = TrainingSnack(str.get(R.string.ui_wo_voice_saved, what), saved.map { s -> s.id })) }
                startRest()
            } catch (e: Exception) {
                _state.update { it.copy(snack = TrainingSnack(str.get(R.string.ui_wo_voice_failed, text))) }
            }
        }
    }

    fun undo(setIds: List<Int>) {
        val a = api() ?: return
        scope.launch {
            try {
                setIds.forEach { a.workoutsDelete("/sets/$it") }
                _state.value.active?.let { w -> _state.update { it.copy(active = WorkoutParse.summary(a.workoutsGet("/${w.id}")), snack = null) } }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun deleteSet(setId: Int) = undo(listOf(setId))

    fun startRest(seconds: Int = _state.value.restTotal) {
        if (seconds <= 0) return
        val end = now() + seconds * 1000L
        _state.update { it.copy(restEndMs = end) }
        onRest(end, seconds)
        restJob?.cancel()
        restJob = scope.launch {
            delay(seconds * 1000L)
            _state.update { if (it.restEndMs == end) it.copy(restEndMs = null) else it }
        }
    }

    fun stopRest() {
        restJob?.cancel()
        _state.update { it.copy(restEndMs = null) }
        onRestCancel()
    }

    fun finish() {
        val a = api() ?: return
        val w = _state.value.active ?: return
        scope.launch {
            try {
                flush(a)
                val s = WorkoutParse.summary(a.workoutsPost("/${w.id}/finish"))
                stopRest()
                _state.update { it.copy(active = null, order = emptyList(), planned = emptyMap(), drafts = emptyMap(), last = emptyMap(), finished = s) }
                if (runCatching { onFinished(s) }.getOrDefault(false)) _state.update { it.copy(snack = TrainingSnack(str.get(R.string.ui_wo_hc_written))) }
                refresh()
            } catch (e: io.github.jarvis.companion.data.ApiException) {
                if (e.code == 404) { // nothing logged: the server dropped the empty workout
                    stopRest()
                    _state.update { it.copy(active = null, order = emptyList(), snack = TrainingSnack(str.get(R.string.ui_wo_empty_discarded))) }
                } else fail(e)
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun discard() {
        val a = api() ?: return
        val w = _state.value.active ?: return
        scope.launch {
            try {
                a.workoutsDelete("/${w.id}")
                stopRest()
                _state.update { it.copy(active = null, order = emptyList(), planned = emptyMap(), drafts = emptyMap(), last = emptyMap()) }
                refresh()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun closeFinished() = _state.update { it.copy(finished = null) }

    fun saveTemplate(workoutId: Int, name: String) {
        val a = api() ?: return
        scope.launch {
            try {
                a.workoutsPost("/templates", JSONObject().put("workout_id", workoutId).put("name", name))
                _state.update { it.copy(snack = TrainingSnack(str.get(R.string.ui_wo_template_saved, name.ifBlank { "…" })), finished = null) }
                refresh()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun deleteTemplate(id: Int) {
        val a = api() ?: return
        scope.launch {
            try {
                a.workoutsDelete("/templates/$id")
                refresh()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun openHistory(exerciseId: Int, range: String = _state.value.historyRange) {
        val a = api() ?: return
        scope.launch {
            try {
                val h = WorkoutParse.history(a.workoutsGet("/exercises/$exerciseId/history?range=$range"))
                _state.update { it.copy(history = h, historyRange = range) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun setMetric(m: ChartMetric) = _state.update { it.copy(metric = m) }

    fun closeHistory() = _state.update { it.copy(history = null) }

    fun setWeeksRange(range: String) {
        val a = api() ?: return
        _state.update { it.copy(weeksRange = range) }
        scope.launch {
            try {
                val weeks = WorkoutParse.weeks(a.workoutsGet("/weeks?range=$range"))
                _state.update { it.copy(weeks = weeks) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun openWorkout(id: Int) {
        val a = api() ?: return
        scope.launch {
            try {
                _state.update { it.copy(detail = WorkoutParse.summary(a.workoutsGet("/$id"))) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun closeWorkout() = _state.update { it.copy(detail = null) }

    fun deleteWorkout(id: Int) {
        val a = api() ?: return
        scope.launch {
            try {
                a.workoutsDelete("/$id")
                _state.update { it.copy(detail = null) }
                refresh()
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun setPrefs(unit: String? = null, sharePartner: Boolean? = null) {
        val a = api() ?: return
        scope.launch {
            try {
                val body = JSONObject().apply {
                    unit?.let { put("unit", it) }
                    sharePartner?.let { put("share_partner", it) }
                }
                val r = a.workoutsPut("/prefs", body)
                _state.update { u -> u.copy(state = u.state?.copy(unit = r.optString("unit", "kg"), sharePartner = r.optBoolean("share_partner"))) }
            } catch (e: Exception) {
                fail(e)
            }
        }
    }

    fun addCustomExercise(name: String, kind: String) {
        val a = api() ?: return
        if (name.isBlank()) return
        scope.launch {
            try {
                val e = WorkoutParse.exercise(a.workoutsPost("/exercises", JSONObject().put("name", name.trim()).put("kind", kind)))
                _state.update { it.copy(exercises = (it.exercises.filter { x -> x.id != e.id } + e)) }
                addExercise(e.id)
            } catch (e: Exception) {
                fail(e)
            }
        }
    }
}

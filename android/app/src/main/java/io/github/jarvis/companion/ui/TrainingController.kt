package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.LocalType
import io.github.jarvis.companion.data.PlanItem
import io.github.jarvis.companion.data.PlanSet
import io.github.jarvis.companion.data.RunLogic
import io.github.jarvis.companion.data.RunRow
import io.github.jarvis.companion.data.PlanLogic
import io.github.jarvis.companion.data.TypeOverlay
import io.github.jarvis.companion.data.WoTemplate
import io.github.jarvis.companion.data.ChartMetric
import io.github.jarvis.companion.data.Draft
import io.github.jarvis.companion.data.LocalSet
import io.github.jarvis.companion.data.LocalWorkout
import io.github.jarvis.companion.data.LocalWorkoutStore
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.WoExercise
import io.github.jarvis.companion.data.WoHistory
import io.github.jarvis.companion.data.WoListItem
import io.github.jarvis.companion.data.WoPack
import io.github.jarvis.companion.data.WoSet
import io.github.jarvis.companion.data.WoState
import io.github.jarvis.companion.data.WoSummary
import io.github.jarvis.companion.data.WoWeek
import io.github.jarvis.companion.data.WorkoutLogic
import io.github.jarvis.companion.data.WorkoutOffline
import io.github.jarvis.companion.data.WorkoutParse
import io.github.jarvis.companion.data.WorkoutVoice
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.time.ZoneId

/** A custom exercise made without a connection: negative [id], replaced by the server's once it exists. */
private data class LocalEx(val cid: String, val id: Int, val name: String, val kind: String, val muscle: String = "", val equipment: String = "")

data class TrainingSnack(val message: String, val undoSetIds: List<Int> = emptyList(), val nonce: Long = System.nanoTime())

data class TrainingUi(
    val state: WoState? = null,
    val exercises: List<WoExercise> = emptyList(),
    val active: WoSummary? = null,
    /** Exercise ids in the active workout, in order (also planned ones without sets yet). */
    val order: List<Int> = emptyList(),
    val last: Map<Int, List<WoSet>> = emptyMap(),
    val planned: Map<Int, List<Draft>> = emptyMap(),
    /** The type's plan per exercise of the running workout (planned sets, rule, rest, superset). */
    val plan: Map<Int, PlanItem> = emptyMap(),
    /** Notes typed per exercise during the session. */
    val notes: Map<Int, String> = emptyMap(),
    /** Values edited on a row that is not ticked yet, keyed "exerciseId:rowIndex". */
    val drafts: Map<String, Draft> = emptyMap(),
    /** Rows added with "+ set" per exercise. */
    val extra: Map<Int, Int> = emptyMap(),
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
    /** Workouts waiting in the outbox (no signal in the gym): "offline · will sync". */
    val pending: Int = 0,
    val loading: Boolean = false,
    val error: String? = null,
    val snack: TrainingSnack? = null,
    /** The plan and week come from the cache (server unreachable): "as of 14:32 · offline". */
    val stale: Boolean = false,
    val asOf: Long = 0,
) {
    val unit get() = state?.unit ?: "kg"
}

/**
 * Training section state. Offline first: the active workout lives in [local] on the phone and every change is
 * one snapshot in the shared outbox ([offline], `POST /workouts/sync`), so logging never waits for the network.
 * Ghosts, the library, templates, history and charts come from [cache] when the server is out of reach.
 */
class TrainingController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val str: Strings,
    private val onRest: (endMs: Long, seconds: Int) -> Unit = { _, _ -> },
    private val onRestCancel: () -> Unit = {},
    private val onFinished: suspend (WoSummary) -> Boolean = { false },
    private val now: () -> Long = System::currentTimeMillis,
    private val local: LocalWorkoutStore,
    private val cache: OfflineCache,
    private val zone: ZoneId = ZoneId.systemDefault(),
) {
    private val _state = MutableStateFlow(TrainingUi())
    val state: StateFlow<TrainingUi> = _state
    private var restJob: Job? = null
    private var pack: WoPack = WoPack()
    private var serverList: List<WoListItem> = emptyList()
    private var localEx: List<LocalEx> = emptyList()

    /** Plan edits made on the phone, laid over the cached server types until the server confirms them. */
    private var overlay: Map<Int, LocalType> = emptyMap()
    private var serverTypes: List<WoTemplate> = emptyList()

    /** The shared outbox; set by the view model (registers the workout sender). */
    var offline: OfflineController? = null
        set(v) {
            field = v
            v?.register(QueuedOp.WORKOUT) { a, op -> sendSync(a, op) }
            v?.register(QueuedOp.EXERCISE) { a, op -> sendExercise(a, op) }
            v?.register(QueuedOp.TEMPLATE) { a, op -> sendTemplate(a, op) }
            v?.register(QueuedOp.TEMPLATE_NEW) { a, op -> sendTemplateNew(a, op) }
            v?.register(QueuedOp.APPLY) { a, op -> sendApply(a, op) }
            v?.let { o -> scope.launch { o.state.collect { st -> _state.update { it.copy(pending = st.pending.count { op -> op.kind == QueuedOp.WORKOUT }) } } } }
        }

    init {
        loadCached()
        showLocal()
        local.active()?.restEndMs?.takeIf { it > now() }?.let { end -> resumeRest(end) }
    }

    private fun fail(e: Exception) = _state.update { it.copy(loading = false, error = e.message ?: "$e") }

    private fun snack(id: Int, vararg args: Any) = _state.update { it.copy(snack = TrainingSnack(str.get(id, *args))) }

    fun clear() {
        restJob?.cancel()
        _state.value = TrainingUi()
        loadCached()
        showLocal()
    }

    fun dismissSnack() = _state.update { it.copy(snack = null) }

    fun dismissError() = _state.update { it.copy(error = null) }

    // -- cache ---------------------------------------------------------------------------------------
    private fun loadCached() {
        cache.getJson(PACK)?.let { pack = WorkoutOffline.pack(it) }
        localEx = cache.getJson(LOCAL_EX)?.optJSONArray("items")?.let { a ->
            (0 until a.length()).mapNotNull { a.optJSONObject(it) }.map { LocalEx(it.optString("cid"), it.optInt("id"), it.optString("name"), it.optString("kind", "weight"), it.optString("muscle"), it.optString("equipment")) }
        }.orEmpty()
        val st = cache.getJson(STATE)?.let(WorkoutParse::state)
        serverList = cache.getJson(LIST)?.let(WorkoutParse::list).orEmpty()
        val weeks = cache.getJson("$WEEKS${_state.value.weeksRange}")?.let(WorkoutParse::weeks)
        overlay = TypeOverlay.fromJson(cache.getJson(OVERLAY))
        serverTypes = st?.templates ?: pack.templates
        _state.update {
            it.copy(
                state = (st ?: it.state ?: WoState(pack.unit, pack.sharePartner, pack.restSeconds, null, WoWeek("", 0, 0, 0.0), pack.templates))
                    .let { s -> s.copy(templates = TypeOverlay.merge(serverTypes, overlay)) }.copy(active = null),
                exercises = (pack.exercises + localExercises()).ifEmpty { it.exercises }, restTotal = st?.restSeconds ?: pack.restSeconds, weeks = weeks ?: it.weeks,
            )
        }
    }

    private fun localExercises() = localEx.map { WoExercise(it.id, "custom_local", it.name, it.name, it.kind, true, it.muscle, it.equipment) }

    private fun saveLocalEx() = cache.put(
        LOCAL_EX,
        JSONObject().put("items", JSONArray(localEx.map { JSONObject().put("cid", it.cid).put("id", it.id).put("name", it.name).put("kind", it.kind).put("muscle", it.muscle).put("equipment", it.equipment) })),
    )

    /** The sync body of [w]; sets of an exercise made offline carry its name so the server can create it. */
    private fun body(w: LocalWorkout): JSONObject = WorkoutOffline.syncBody(w) { id -> localExercises().firstOrNull { it.id == id } }

    private fun sameName(a: String, b: String) = a.trim().equals(b.trim(), ignoreCase = true)

    /** The server now has [e] for the offline exercise [lx]: use its id everywhere and forget the local one. */
    private fun adopt(lx: LocalEx, e: WoExercise) {
        localEx = localEx.filter { it.cid != lx.cid }
        saveLocalEx()
        pack = pack.copy(exercises = pack.exercises.filter { it.id != e.id } + e)
        _state.update { u -> u.copy(exercises = (pack.exercises + localExercises()), extra = u.extra.mapKeys { (k, _) -> if (k == lx.id) e.id else k }) }
        for (w in localWorkouts()) local.update(WorkoutOffline.remapExercise(w, lx.id, e.id))
        local.active()?.let { commit(it) } ?: showLocal()
    }

    /** After a refresh: offline exercises the server knows by name by now are swapped for its ones. */
    private fun reconcileLocalEx() {
        for (lx in localEx) pack.exercises.firstOrNull { sameName(it.nameEn, lx.name) || sameName(it.nameDe, lx.name) }?.let { adopt(lx, it) }
    }

    private suspend fun sendExercise(a: Api, op: QueuedOp) {
        val body = JSONObject(op.text)
        val e = WorkoutParse.exercise(a.workoutsPost("/exercises", body))
        localEx.firstOrNull { it.cid == body.optString("client_id") }?.let { adopt(it, e) }
    }

    /** All local workouts, oldest first (the finished ones waiting for the server, then the active one). */
    private fun localWorkouts(): List<LocalWorkout> = local.pending() + listOfNotNull(local.active())

    /** Pushes the local state (active workout, unsynced history) into the UI. */
    private fun showLocal() {
        val a = local.active()
        val ex = _state.value.exercises
        val unsynced = local.pending()
        val synced = unsynced.mapNotNull { it.serverId }.toSet() + listOfNotNull(a?.serverId)
        _state.update { u ->
            u.copy(
                active = a?.let { WorkoutOffline.summary(it, ex) },
                order = a?.order.orEmpty(), planned = a?.planned.orEmpty(), last = a?.last.orEmpty(),
                plan = a?.plan.orEmpty(), notes = a?.notes.orEmpty(),
                list = unsynced.reversed().map { WorkoutOffline.listItem(it, ex) } + serverList.filter { it.id !in synced },
            )
        }
    }

    /** Saves [w] as the active workout (badges recomputed), shows it and puts its snapshot in the outbox. */
    private fun commit(w: LocalWorkout, upload: Boolean = true) {
        val prs = WorkoutOffline.localPrs(pack.records, local.pending() + w)
        val next = WorkoutOffline.withLocalPrs(w, prs)
        local.setActive(next)
        showLocal()
        if (upload && next.sets.isNotEmpty()) submit(next)
    }

    private fun submit(w: LocalWorkout) {
        offline?.submit(QueuedOp.WORKOUT, opId(w.cid), body(w).toString())
    }

    // -- server refresh ------------------------------------------------------------------------------
    fun refresh() {
        showLocal()
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val excl = local.active()?.serverId?.let { "?exclude=$it" }.orEmpty()
                val p = a.workoutsGet("/offline$excl")
                val st = a.workoutsGet("/state")
                val list = a.workoutsGet("/list?limit=20")
                val weeks = a.workoutsGet("/weeks?range=${_state.value.weeksRange}")
                cache.put(PACK, p)
                cache.put(STATE, st)
                cache.put(LIST, list)
                cache.put("$WEEKS${_state.value.weeksRange}", weeks)
                saveOverlay(overlay.filterValues { !it.synced }) // what the server confirmed is in the fresh list now
                loadCached()
                reconcileLocalEx()
                _state.update { it.copy(loading = false, error = null, stale = false, asOf = 0) }
                local.active()?.let { commit(it, upload = false) } ?: showLocal()
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) _state.update { it.copy(loading = false, stale = true, asOf = cache.savedAt(STATE) ?: 0) } else fail(e)
            }
        }
    }

    // -- the active workout (no network needed) ------------------------------------------------------
    /** Start a workout (from a template: its exercises are planned with their sets and last time's values). */
    fun start(templateId: Int? = null) {
        local.active()?.let { showLocal(); return } // one at a time: continue it
        val tpl = templateId?.let { id -> (_state.value.state?.templates.orEmpty() + pack.templates).firstOrNull { it.id == id } }
        val plan = tpl?.items.orEmpty()
        val w = LocalWorkout(
            cid = OfflineLogic.newId(), localId = local.newLocalId(), startedAt = WorkoutOffline.localTime(now(), zone),
            title = tpl?.name.orEmpty(), templateId = tpl?.id.takeIf { (it ?: 0) > 0 }, order = plan.map { it.first }.distinct(),
            planned = plan.toMap(),
            // "previous" = last time of the same type; an exercise missing there falls back to its latest session anywhere
            last = plan.associate { it.first to (tpl?.previous?.get(it.first)?.takeIf { p -> p.isNotEmpty() } ?: lastOf(it.first)) },
            plan = tpl?.plan.orEmpty().associateBy { it.exerciseId }, templateRev = tpl?.rev?.takeIf { tpl.id > 0 },
        )
        _state.update { it.copy(finished = null, drafts = emptyMap(), extra = emptyMap()) }
        commit(w)
    }

    private fun lastOf(exerciseId: Int): List<WoSet> = pack.last[exerciseId].orEmpty()

    fun addExercise(exerciseId: Int) {
        val w = local.active() ?: return
        if (exerciseId in w.order) return
        commit(w.copy(order = w.order + exerciseId, last = w.last + (exerciseId to (w.last[exerciseId] ?: lastOf(exerciseId)))), upload = false)
    }

    fun removePlanned(exerciseId: Int) {
        val w = local.active() ?: return
        if (w.sets.any { it.exerciseId == exerciseId }) return
        _state.update { u -> u.copy(drafts = u.drafts.filterKeys { !it.startsWith("$exerciseId:") }, extra = u.extra - exerciseId) }
        commit(w.copy(order = w.order - exerciseId, planned = w.planned - exerciseId, plan = w.plan - exerciseId), upload = false)
    }

    /** The running workout (null when none). */
    fun localWorkout(): LocalWorkout? = local.active()

    private fun key(exerciseId: Int, index: Int) = "$exerciseId:$index"

    /** The rows of one exercise of the running workout (plan, previous values of the same type, saved sets). */
    fun rowsOf(w: LocalWorkout, exerciseId: Int, extra: Int = _state.value.extra[exerciseId] ?: 0): List<RunRow> =
        RunLogic.rows(w.plan[exerciseId] ?: w.planned[exerciseId]?.let { d -> PlanItem(exerciseId, d.map { PlanSet("working", it.reps, it.weightKg, it.seconds, it.metres) }) },
            w.sets.filter { it.exerciseId == exerciseId }.map { WorkoutOffline.woSet(it, w.localId) }, w.last[exerciseId].orEmpty(), extra)

    /** Edit the values of a row that is not ticked yet (kept until it is ticked). */
    fun setRowDraft(exerciseId: Int, index: Int, d: Draft) = _state.update { it.copy(drafts = it.drafts + (key(exerciseId, index) to d)) }

    /** "+ set": one more row for [exerciseId], prefilled from the last set done. */
    fun addSetRow(exerciseId: Int) = _state.update { it.copy(extra = it.extra + (exerciseId to ((it.extra[exerciseId] ?: 0) + 1))) }

    fun setNote(exerciseId: Int, text: String) {
        val w = local.active() ?: return
        commit(w.copy(notes = if (text.isBlank()) w.notes - exerciseId else w.notes + (exerciseId to text)), upload = false)
    }

    /**
     * One tap on the check of row [index]: the set is saved on the phone with the row's values (the plan target unless edited),
     * the plan target and superset group attached, the rest timer starts (the exercise's own time; none before a drop set or inside a superset).
     */
    fun tickRow(exerciseId: Int, index: Int) {
        val w = local.active() ?: return
        val rows = rowsOf(w, exerciseId)
        val row = rows.getOrNull(index)?.takeIf { it.done == null } ?: return
        val carry = w.sets.lastOrNull { it.exerciseId == exerciseId && !it.warmup }?.draft()
        val d = _state.value.drafts[key(exerciseId, index)] ?: RunLogic.tickDraft(row, carry)
        if (!WorkoutLogic.canTick(d)) return
        val item = w.plan[exerciseId]
        val s = RunLogic.tickSet(OfflineLogic.newId(), local.newLocalId(), exerciseId, row, d, item, WorkoutOffline.localTime(now(), zone))
        _state.update { it.copy(drafts = it.drafts - key(exerciseId, index)) }
        commit(w.copy(sets = w.sets + s, order = (w.order + exerciseId).distinct()))
        val group = RunLogic.groups(w.order, w.plan).firstOrNull { exerciseId in it }
        val midSuperset = item?.superset != null && group != null && group.last() != exerciseId
        val secs = RunLogic.restAfter(item, rows.getOrNull(index + 1)?.type, _state.value.restTotal)
        if (!midSuperset && secs > 0) startRest(secs)
        if (local.active()?.sets?.firstOrNull { it.cid == s.cid }?.pr?.isNotEmpty() == true) snack(R.string.ui_wo_pr_snack)
    }

    /** Change a logged set's values (on the phone; the upload carries the change). */
    fun editSet(setId: Int, d: Draft) {
        val w = local.active() ?: return
        if (!WorkoutLogic.canTick(d)) return
        commit(w.copy(sets = w.sets.map { if (it.localId == setId) it.copy(weightKg = d.weightKg, reps = d.reps, seconds = d.seconds, metres = d.metres, prConfirmed = false) else it }))
    }

    fun undo(setIds: List<Int>) {
        val w = local.active() ?: return
        val gone = w.sets.filter { it.localId in setIds }
        if (gone.isEmpty()) return
        val left = w.copy(sets = w.sets - gone.toSet(), deleted = (w.deleted + gone.map { it.cid }).distinct())
        _state.update { it.copy(snack = null) }
        local.setActive(left)
        commit(left, upload = false)
        if (left.serverId != null || offline?.queued(QueuedOp.WORKOUT)?.any { it.id == opId(w.cid) } == true) submit(left)
    }

    fun deleteSet(setId: Int) = undo(listOf(setId))

    /**
     * A phrase from the exercise's mic ("3x8 mit 60") through the server's parser; without a connection the
     * phone reads it itself ([WorkoutVoice]) and the sets go out with the workout snapshot once online.
     */
    fun voice(exerciseId: Int, text: String) {
        val w0 = local.active() ?: return
        if (text.isBlank()) return
        val a = api() ?: return voiceLocal(exerciseId, text)
        scope.launch {
            try {
                var w = local.active() ?: w0
                if (w.serverId == null) { // the server needs the workout before it can add to it
                    w = WorkoutOffline.applySync(w, a.workoutsPost("/sync", body(w)))
                    local.update(w)
                }
                val cid = OfflineLogic.newId()
                val r = a.workoutsPost("/${w.serverId}/log", JSONObject().put("text", text).put("exercise_id", exerciseId).put("client_id", cid))
                val saved = WorkoutParse.sets(r.optJSONArray("sets"))
                val cur = local.active() ?: return@launch
                val added = saved.mapIndexed { i, s ->
                    LocalSet(
                        if (saved.size > 1) "$cid:$i" else cid, local.newLocalId(), s.exerciseId, s.weightKg, s.reps, s.seconds, s.metres,
                        s.warmup, s.doneAt, s.id, s.pr, prConfirmed = true,
                    )
                }
                commit(cur.copy(serverId = w.serverId, sets = cur.sets + added, order = (cur.order + exerciseId).distinct()))
                val d = saved.firstOrNull()?.let(WorkoutLogic::draftOf) ?: Draft()
                val what = "${saved.size}× " + WorkoutLogic.rowText(d, _state.value.unit)
                _state.update { it.copy(snack = TrainingSnack(str.get(R.string.ui_wo_voice_saved, what), added.map { s -> s.localId })) }
                startRest()
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) voiceLocal(exerciseId, text) else snack(R.string.ui_wo_voice_failed, text)
            }
        }
    }

    /** Offline voice log: the phrase is read on the phone and saved as ordinary local sets (client ids, queued). */
    private fun voiceLocal(exerciseId: Int, text: String) {
        val w = local.active() ?: return
        val v = WorkoutVoice.parse(text, _state.value.exercises, _state.value.unit, exerciseId)
        if (v == null) return snack(R.string.ui_wo_voice_failed, text)
        val eid = v.exerciseId ?: exerciseId
        val at = WorkoutOffline.localTime(now(), zone)
        val added = (1..v.sets).map { LocalSet(OfflineLogic.newId(), local.newLocalId(), eid, v.weightKg, v.reps, null, null, false, at) }
        commit(w.copy(sets = w.sets + added, order = (w.order + eid).distinct()))
        val what = "${added.size}× " + WorkoutLogic.rowText(Draft(v.weightKg, v.reps, null, null), _state.value.unit)
        _state.update { it.copy(snack = TrainingSnack(str.get(R.string.ui_wo_voice_saved, what), added.map { s -> s.localId })) }
        startRest()
    }

    fun startRest(seconds: Int = _state.value.restTotal) {
        if (seconds <= 0) return
        val end = now() + seconds * 1000L
        local.active()?.let { local.setActive(it.copy(restEndMs = end)) }
        onRest(end, seconds)
        resumeRest(end)
    }

    private fun resumeRest(end: Long) {
        _state.update { it.copy(restEndMs = end) }
        restJob?.cancel()
        restJob = scope.launch {
            delay((end - now()).coerceAtLeast(0))
            _state.update { if (it.restEndMs == end) it.copy(restEndMs = null) else it }
        }
    }

    fun stopRest() {
        restJob?.cancel()
        _state.update { it.copy(restEndMs = null) }
        local.active()?.let { local.setActive(it.copy(restEndMs = null)) }
        onRestCancel()
    }

    /** Finish on the phone: it moves to the unsynced history and goes out with the next upload. */
    fun finish() {
        val w = local.active() ?: return
        stopRest()
        if (w.sets.isEmpty()) {
            discardLocal(w)
            snack(R.string.ui_wo_empty_discarded)
            return
        }
        val done = w.copy(finishedAt = WorkoutOffline.localTime(now(), zone), restEndMs = null)
        local.putPending(done)
        local.setActive(null)
        _state.update { it.copy(drafts = emptyMap(), extra = emptyMap(), finished = WorkoutOffline.summary(done, it.exercises)) }
        showLocal()
        submit(done)
    }

    fun discard() {
        val w = local.active() ?: return
        stopRest()
        discardLocal(w)
    }

    private fun discardLocal(w: LocalWorkout) {
        local.setActive(null)
        local.removePending(w.cid)
        _state.update { it.copy(drafts = emptyMap(), extra = emptyMap()) }
        showLocal()
        val o = offline ?: return
        val queued = o.queued(QueuedOp.WORKOUT).any { it.id == opId(w.cid) }
        if (w.serverId == null && !queued) return // never left the phone
        o.submit(QueuedOp.WORKOUT, opId(w.cid), WorkoutOffline.discardBody(w.cid).toString())
    }

    // -- sync (runs inside the outbox flush) ---------------------------------------------------------
    private suspend fun sendSync(a: Api, op: QueuedOp) {
        val body = JSONObject(op.text)
        val r = a.workoutsPost("/sync", body)
        if (body.optBoolean("discard")) return
        val cid = body.optString("client_id")
        val w = local.find(cid) ?: return
        if (r.optBoolean("deleted")) { // finished empty: nothing kept
            local.removePending(cid)
            showLocal()
            return
        }
        val synced = WorkoutOffline.applySync(w, r)
        local.update(synced)
        val finished = w.finishedAt != null && local.active()?.cid != cid
        if (finished && body(synced).toString() == op.text) {
            local.removePending(cid)
            r.optJSONObject("workout")?.let(WorkoutParse::summary)?.let { s ->
                if (runCatching { onFinished(s) }.getOrDefault(false)) snack(R.string.ui_wo_hc_written)
                _state.update { u -> if (u.finished?.id == w.localId) u.copy(finished = s) else u }
            }
            refresh()
        } else if (local.active()?.cid == cid) {
            commit(local.active()!!, upload = false)
        } else {
            showLocal()
        }
    }

    // -- templates, history, prefs -------------------------------------------------------------------
    fun closeFinished() = _state.update { it.copy(finished = null) }

    fun saveTemplate(workoutId: Int, name: String) {
        if (workoutId < 0) { // not synced yet: the server saves it with the upload
            val w = local.pending().firstOrNull { it.localId == workoutId }
            if (w == null) {
                // already synced meanwhile: the summary now carries the server id
                val sid = _state.value.finished?.id?.takeIf { it > 0 } ?: return snack(R.string.ui_wo_needs_connection)
                return saveTemplate(sid, name)
            }
            val next = w.copy(saveTemplate = name.ifBlank { w.title.ifBlank { "Workout ${w.startedAt.take(10)}" } })
            local.putPending(next)
            submit(next)
            _state.update { it.copy(snack = TrainingSnack(str.get(R.string.ui_wo_template_saved, name.ifBlank { "…" })), finished = null) }
            return
        }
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

    // -- the plan: workout types (all writes go through the outbox, so they work offline too) --------
    private fun saveOverlay(next: Map<Int, LocalType>) {
        overlay = next
        cache.put(OVERLAY, TypeOverlay.toJson(next))
        _state.update { u -> u.copy(state = u.state?.copy(templates = TypeOverlay.merge(serverTypes, next))) }
    }

    /**
     * Change a type. [base] is the version on screen; the edit is based on the revision the server last gave us (kept across
     * several offline edits), the phone shows the edited type at once and the full doc goes out as one queued PUT (latest wins).
     */
    fun editType(base: WoTemplate, name: String? = null, note: String? = null, items: List<PlanItem>? = null, archived: Boolean? = null) {
        val ex = _state.value.exercises.associateBy { it.id }
        val plan = items ?: base.plan
        val next = base.copy(
            name = name?.trim()?.ifBlank { null } ?: base.name, note = note ?: base.note, plan = plan, archived = archived ?: base.archived,
            items = plan.map { it.exerciseId to it.sets.map { s -> s.draft() } },
            exercisesEn = plan.map { ex[it.exerciseId]?.nameEn ?: "#${it.exerciseId}" },
            exercisesDe = plan.map { ex[it.exerciseId]?.nameDe ?: "#${it.exerciseId}" },
        )
        val prev = overlay[base.id]
        val lt = LocalType(next, prev?.baseRev ?: base.rev, false, prev?.cid)
        if (base.id < 0) { // made offline and not on the server yet: the queued create carries the latest content
            val cid = lt.cid ?: return
            if (archived == true) {
                offline?.drop("tplc:$cid")
                saveOverlay(overlay - base.id)
            } else {
                saveOverlay(overlay + (base.id to lt))
                offline?.submit(QueuedOp.TEMPLATE_NEW, "tplc:$cid", TypeOverlay.createOp(lt).toString())
            }
            return
        }
        saveOverlay(overlay + (base.id to lt))
        offline?.submit(QueuedOp.TEMPLATE, "tpl:${base.id}", TypeOverlay.putOp(lt).toString())
    }

    /** A new, empty type. Without a connection it lives on the phone (negative id, client id) and is created on the server later. */
    fun createType(name: String) {
        val n = name.trim().ifBlank { return }
        val lt = LocalType(WoTemplate(local.newLocalId(), n, emptyList(), emptyList(), emptyList()), 0, false, OfflineLogic.newId())
        saveOverlay(overlay + (lt.type.id to lt))
        offline?.submit(QueuedOp.TEMPLATE_NEW, "tplc:${lt.cid}", TypeOverlay.createOp(lt).toString())
    }

    private suspend fun sendTemplateNew(a: Api, op: QueuedOp) {
        val body = JSONObject(op.text)
        val t = WorkoutParse.template(a.workoutsPost("/templates", body))
        val old = overlay.values.firstOrNull { it.cid == body.optString("client_id") }
        // edits made meanwhile (the queued create was replaced) are not lost: keep them as a PUT on the real type
        val mine = old?.type
        saveOverlay((overlay - (old?.type?.id ?: 0)) + (t.id to LocalType(t, t.rev, synced = true)))
        if (mine != null && (mine.plan != t.plan || mine.name != t.name)) {
            val lt = LocalType(mine.copy(id = t.id, rev = t.rev), t.rev, false)
            saveOverlay(overlay + (t.id to lt))
            offline?.submit(QueuedOp.TEMPLATE, "tpl:${t.id}", TypeOverlay.putOp(lt).toString())
        }
    }

    private suspend fun sendTemplate(a: Api, op: QueuedOp) {
        val body = JSONObject(op.text)
        val id = body.getInt("id")
        body.remove("id")
        try {
            val t = WorkoutParse.template(a.workoutsPut("/templates/$id", body))
            // keep a newer local edit (queued while this one was on the wire); otherwise show the server's version until the next refresh
            val mine = overlay[id]
            if (mine == null || (mine.type.plan == t.plan && mine.type.name == t.name && mine.type.note == t.note)) {
                saveOverlay(overlay + (id to LocalType(t, t.rev, synced = true)))
            } else { // edited again while this one was on the wire: that edit now builds on the revision the server just made
                val next = mine.copy(baseRev = t.rev)
                saveOverlay(overlay + (id to next))
                offline?.submit(QueuedOp.TEMPLATE, "tpl:$id", TypeOverlay.putOp(next).toString())
            }
        } catch (e: ApiException) {
            if (e.code != 409) throw e
            // someone else changed the plan: drop our edit, show the current version and say so
            saveOverlay((overlay - id).let { m -> PlanLogic.staleTemplate(e.message)?.let { m + (id to LocalType(WorkoutParse.template(it), WorkoutParse.template(it).rev, synced = true)) } ?: m })
            snack(R.string.ui_tr_stale)
            refresh()
        }
    }

    /**
     * Apply the ticked proposals of a finished workout to its type (`POST /workouts/{id}/apply`). The phone shows the new targets
     * at once; the call is queued, so it goes out when there is a connection (the server applies each exercise once).
     */
    fun applyProposals(summary: WoSummary, ids: Set<Int>) {
        if (summary.id <= 0 || ids.isEmpty()) return
        summary.templateId?.let { tid ->
            serverTypes.firstOrNull { it.id == tid }?.let { t ->
                val items = PlanLogic.applyLocal(t.plan, summary.proposals, ids)
                saveOverlay(overlay + (tid to LocalType(t.copy(plan = items, rev = t.rev + 1, items = items.map { it.exerciseId to it.sets.map { s -> s.draft() } }), t.rev, synced = true)))
            }
        }
        _state.update { u -> u.copy(finished = u.finished?.takeIf { it.id == summary.id }?.let { f -> f.copy(proposals = f.proposals.map { p -> if (p.exerciseId in ids) p.copy(applied = true) else p }) } ?: u.finished) }
        offline?.submit(QueuedOp.APPLY, "apply:${summary.id}", PlanLogic.applyBody(ids).put("workout_id", summary.id).toString())
        snack(R.string.ui_tr_applied)
    }

    private suspend fun sendApply(a: Api, op: QueuedOp) {
        val body = JSONObject(op.text)
        val wid = body.getInt("workout_id")
        body.remove("workout_id")
        try {
            val r = a.workoutsPost("/$wid/apply", body)
            r.optJSONObject("template")?.let(WorkoutParse::template)?.let { t -> saveOverlay(overlay + (t.id to LocalType(t, t.rev, synced = true))) }
        } catch (e: ApiException) {
            if (e.code != 404) throw e // no proposals (any more): nothing to apply
        }
    }

    fun deleteTemplate(id: Int) = online { a ->
        a.workoutsDelete("/templates/$id")
        refresh()
    }

    /** Runs [block] on the server; without a connection it says so instead of failing loudly. */
    private fun online(block: suspend (Api) -> Unit) {
        val a = api() ?: return
        scope.launch {
            try {
                block(a)
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) snack(R.string.ui_wo_needs_connection) else fail(e)
            }
        }
    }

    fun openHistory(exerciseId: Int, range: String = _state.value.historyRange) {
        val key = "$HISTORY$exerciseId:$range"
        fun show(o: JSONObject?) {
            val ex = _state.value.exercises.firstOrNull { it.id == exerciseId }
            val base = o?.let(WorkoutParse::history)
                ?: ex?.let { io.github.jarvis.companion.data.WoHistory(it, emptyList(), emptyList(), null, null) } ?: return
            val synced = localWorkouts().mapNotNull { it.serverId }.toSet()
            val mine = WorkoutOffline.points(exerciseId, localWorkouts())
            _state.update {
                it.copy(
                    history = base.copy(points = base.points.filter { p -> p.workoutId !in synced } + mine, sessions = base.sessions.filter { p -> p.workoutId !in synced } + mine),
                    historyRange = range,
                )
            }
        }
        val a = api() ?: return show(cache.getJson(key))
        scope.launch {
            try {
                val o = a.workoutsGet("/exercises/$exerciseId/history?range=$range")
                cache.put(key, o)
                show(o)
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) show(cache.getJson(key)) else fail(e)
            }
        }
    }

    fun setMetric(m: ChartMetric) = _state.update { it.copy(metric = m) }

    fun closeHistory() = _state.update { it.copy(history = null) }

    fun setWeeksRange(range: String) {
        _state.update { it.copy(weeksRange = range) }
        cache.getJson("$WEEKS$range")?.let { o -> _state.update { it.copy(weeks = WorkoutParse.weeks(o)) } }
        val a = api() ?: return
        scope.launch {
            try {
                val o = a.workoutsGet("/weeks?range=$range")
                cache.put("$WEEKS$range", o)
                _state.update { it.copy(weeks = WorkoutParse.weeks(o)) }
            } catch (e: Exception) {
                if (!OfflineLogic.isOffline(e)) fail(e)
            }
        }
    }

    fun openWorkout(id: Int) {
        if (id < 0) {
            localWorkouts().firstOrNull { it.localId == id }?.let { w -> _state.update { it.copy(detail = WorkoutOffline.summary(w, it.exercises)) } }
            return
        }
        val key = "$DETAIL$id"
        val a = api() ?: return
        scope.launch {
            try {
                val o = a.workoutsGet("/$id")
                cache.put(key, o)
                _state.update { it.copy(detail = WorkoutParse.summary(o)) }
            } catch (e: Exception) {
                val c = cache.getJson(key)
                if (OfflineLogic.isOffline(e) && c != null) _state.update { it.copy(detail = WorkoutParse.summary(c)) } else if (OfflineLogic.isOffline(e)) snack(R.string.ui_wo_needs_connection) else fail(e)
            }
        }
    }

    fun closeWorkout() = _state.update { it.copy(detail = null) }

    fun deleteWorkout(id: Int) {
        if (id < 0) {
            local.pending().firstOrNull { it.localId == id }?.let(::discardLocal)
            _state.update { it.copy(detail = null) }
            return
        }
        online { a ->
            a.workoutsDelete("/$id")
            _state.update { it.copy(detail = null) }
            refresh()
        }
    }

    fun setPrefs(unit: String? = null, sharePartner: Boolean? = null) = online { a ->
        val body = JSONObject().apply {
            unit?.let { put("unit", it) }
            sharePartner?.let { put("share_partner", it) }
        }
        val r = a.workoutsPut("/prefs", body)
        _state.update { u -> u.copy(state = u.state?.copy(unit = r.optString("unit", "kg"), sharePartner = r.optBoolean("share_partner"))) }
    }

    /** A custom exercise; without a connection it is made on the phone and queued (`client_id`, deduped by the server). */
    fun addCustomExercise(name: String, kind: String, muscle: String = "", equipment: String = "") {
        val n = name.trim()
        if (n.isEmpty()) return
        val a = api() ?: return addCustomLocal(n, kind, muscle, equipment)
        scope.launch {
            try {
                val e = WorkoutParse.exercise(a.workoutsPost("/exercises", JSONObject().put("name", n).put("kind", kind).put("muscle", muscle).put("equipment", equipment).put("client_id", OfflineLogic.newId())))
                _state.update { it.copy(exercises = (it.exercises.filter { x -> x.id != e.id } + e)) }
                pack = pack.copy(exercises = pack.exercises.filter { x -> x.id != e.id } + e)
                addExercise(e.id)
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) addCustomLocal(n, kind, muscle, equipment) else fail(e)
            }
        }
    }

    private fun addCustomLocal(name: String, kind: String, muscle: String = "", equipment: String = "") {
        _state.value.exercises.firstOrNull { sameName(it.nameEn, name) || sameName(it.nameDe, name) }?.let { return addExercise(it.id) }
        val lx = LocalEx(OfflineLogic.newId(), local.newLocalId(), name, kind, muscle, equipment)
        localEx = localEx + lx
        saveLocalEx()
        _state.update { it.copy(exercises = it.exercises + localExercises().filter { x -> x.id == lx.id }) }
        offline?.submit(QueuedOp.EXERCISE, "ex:${lx.cid}", JSONObject().put("name", name).put("kind", kind).put("muscle", muscle).put("equipment", equipment).put("client_id", lx.cid).toString())
        addExercise(lx.id)
    }

    companion object {
        const val PACK = "workouts/pack"
        const val OVERLAY = "workouts/types-local"
        const val LOCAL_EX = "workouts/local-exercises"
        const val STATE = "workouts/state"
        const val LIST = "workouts/list"
        const val WEEKS = "workouts/weeks:"
        const val HISTORY = "workouts/history:"
        const val DETAIL = "workouts/detail:"

        fun opId(cid: String) = "wo:$cid"
    }
}

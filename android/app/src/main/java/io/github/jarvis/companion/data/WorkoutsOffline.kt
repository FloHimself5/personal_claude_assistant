package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.math.max
import kotlin.math.roundToLong

/**
 * Offline-first workouts (docs/workouts.md "Offline"): the active session lives on the phone ([LocalWorkoutStore]),
 * every change goes to the outbox as one snapshot per workout (`POST /workouts/sync`, upserted by client ids),
 * and ghosts, the library, templates and records come from a cached pack (`GET /workouts/offline`).
 */
data class LocalSet(
    /** Client id: the server's `client_id`, so a replayed upload never adds the set twice. */
    val cid: String,
    /** Negative id the UI uses (server ids are positive). */
    val localId: Int,
    val exerciseId: Int,
    val weightKg: Double?,
    val reps: Int?,
    val seconds: Int?,
    val metres: Double?,
    val warmup: Boolean,
    /** Naive local ISO time, as the server stores it. */
    val doneAt: String,
    val serverId: Int? = null,
    val pr: List<String> = emptyList(),
    /** True once the server's PR flags replaced the local guess. */
    val prConfirmed: Boolean = false,
    /** Cardio numbers (treadmill): carried to the server like the rest of the set. */
    val speedKmh: Double? = null,
    val inclinePct: Double? = null,
    val level: Double? = null,
    /** What the plan asked for on this row (kg on the wire), so the server can tell whether the plan was met. */
    val targetReps: Int? = null,
    val targetWeight: Double? = null,
    val superset: String? = null,
) {
    fun draft() = Draft(weightKg, reps, seconds, metres, speedKmh, inclinePct, level)
}

data class LocalWorkout(
    val cid: String,
    val localId: Int,
    val startedAt: String,
    val finishedAt: String? = null,
    val title: String = "",
    val templateId: Int? = null,
    val sets: List<LocalSet> = emptyList(),
    /** Client ids of sets deleted on the phone (sent so the server copy goes too). */
    val deleted: List<String> = emptyList(),
    val order: List<Int> = emptyList(),
    val planned: Map<Int, List<Draft>> = emptyMap(),
    /** Last time's sets per exercise, taken from the pack when the exercise was added (ghost rows). */
    val last: Map<Int, List<WoSet>> = emptyMap(),
    val serverId: Int? = null,
    /** "Save as template" chosen before the workout was synced: the server saves it with the upload. */
    val saveTemplate: String = "",
    val restEndMs: Long? = null,
    /** The type's plan per exercise (planned sets, rule, rest, superset) when started from a type. */
    val plan: Map<Int, PlanItem> = emptyMap(),
    val templateRev: Int? = null,
    /** Notes per exercise typed during the session (kept on the phone). */
    val notes: Map<Int, String> = emptyMap(),
)

/** All-time bests of one exercise (as `workouts/stats.py` Records). */
data class WoRecords(
    val weight: Double = 0.0,
    val e1rm: Double = 0.0,
    val reps: Int = 0,
    val seconds: Int = 0,
    val metres: Double = 0.0,
    val repsAt: Map<Double, Int> = emptyMap(),
) {
    val empty get() = weight == 0.0 && e1rm == 0.0 && reps == 0 && seconds == 0 && metres == 0.0 && repsAt.isEmpty()
}

/** The cached `GET /workouts/offline` answer. */
data class WoPack(
    val unit: String = "kg",
    val sharePartner: Boolean = false,
    val restSeconds: Int = 120,
    val exercises: List<WoExercise> = emptyList(),
    val templates: List<WoTemplate> = emptyList(),
    val last: Map<Int, List<WoSet>> = emptyMap(),
    val records: Map<Int, WoRecords> = emptyMap(),
)

object WorkoutOffline {
    private val ISO: DateTimeFormatter = DateTimeFormatter.ISO_LOCAL_DATE_TIME

    fun localTime(ms: Long, zone: ZoneId = ZoneId.systemDefault()): String =
        LocalDateTime.ofInstant(Instant.ofEpochMilli(ms), zone).withNano(0).format(ISO)

    private fun round1(v: Double) = (v * 10).roundToLong() / 10.0

    /** Epley, as the server: w × (1 + reps/30), one rep is the weight itself; null without weight or reps. */
    fun e1rm(weight: Double?, reps: Int?): Double? {
        if (weight == null || weight <= 0 || reps == null || reps < 1) return null
        return round1(if (reps == 1) weight else weight * (1 + reps / 30.0))
    }

    /** Which records [s] beats compared with [best] (the earlier sets); same rules as the server's `pr_kinds`. */
    fun prKinds(s: LocalSet, best: WoRecords): List<String> {
        if (s.warmup) return emptyList()
        val out = mutableListOf<String>()
        val w = s.weightKg ?: 0.0
        val r = s.reps ?: 0
        when {
            w > 0 && r > 0 -> {
                if (best.weight > 0 && w > best.weight) out += "weight"
                val e = e1rm(w, r) ?: 0.0
                if (best.e1rm > 0 && e > best.e1rm + 0.05) out += "e1rm"
                val prev = best.repsAt[w]
                if (prev != null && prev > 0 && r > prev && "weight" !in out) out += "reps"
            }
            r > 0 -> if (best.reps > 0 && r > best.reps) out += "reps"
            (s.seconds ?: 0) > 0 -> if (best.seconds > 0 && s.seconds!! > best.seconds) out += "time"
            (s.metres ?: 0.0) > 0 -> if (best.metres > 0 && s.metres!! > best.metres) out += "distance"
        }
        return out
    }

    fun absorb(s: LocalSet, best: WoRecords): WoRecords {
        if (s.warmup) return best
        val w = s.weightKg ?: 0.0
        val r = s.reps ?: 0
        return when {
            w > 0 && r > 0 -> best.copy(
                weight = max(best.weight, w),
                e1rm = max(best.e1rm, e1rm(w, r) ?: 0.0),
                repsAt = best.repsAt + (w to max(best.repsAt[w] ?: 0, r)),
            )
            r > 0 -> best.copy(reps = max(best.reps, r))
            (s.seconds ?: 0) > 0 -> best.copy(seconds = max(best.seconds, s.seconds!!))
            (s.metres ?: 0.0) > 0 -> best.copy(metres = max(best.metres, s.metres!!))
            else -> best
        }
    }

    /**
     * Local PR kinds by set client id for [workouts] (oldest first; the active one last), against the server's
     * all-time [records]. As on the server, an exercise's first workout is the baseline and gets no badges.
     */
    fun localPrs(records: Map<Int, WoRecords>, workouts: List<LocalWorkout>): Map<String, List<String>> {
        val best = records.toMutableMap()
        val first = mutableMapOf<Int, String>()
        val out = mutableMapOf<String, List<String>>()
        for (w in workouts) {
            for (s in w.sets.sortedBy { it.doneAt }) {
                val b = best[s.exerciseId] ?: WoRecords()
                val hasHistory = !(records[s.exerciseId]?.empty ?: true)
                val f = first.getOrPut(s.exerciseId) { w.cid }
                if (hasHistory || f != w.cid) prKinds(s, b).takeIf { it.isNotEmpty() }?.let { out[s.cid] = it }
                best[s.exerciseId] = absorb(s, b)
            }
        }
        return out
    }

    /** [w] with every unconfirmed set's badge from [localPrs] (server-confirmed ones keep the server's). */
    fun withLocalPrs(w: LocalWorkout, prs: Map<String, List<String>>): LocalWorkout =
        w.copy(sets = w.sets.map { if (it.prConfirmed) it else it.copy(pr = prs[it.cid].orEmpty()) })

    private fun minutes(from: String, to: String): Int = runCatching {
        (java.time.Duration.between(LocalDateTime.parse(from), LocalDateTime.parse(to)).toMinutes()).toInt()
    }.getOrDefault(0).coerceAtLeast(0)

    fun woSet(s: LocalSet, workoutId: Int) =
        WoSet(s.localId, workoutId, s.exerciseId, s.weightKg, s.reps, s.seconds, s.metres, s.warmup, s.doneAt, s.pr, s.speedKmh, s.inclinePct, s.level, s.targetReps, s.targetWeight, s.superset)

    fun volume(sets: List<LocalSet>): Double = round1(sets.filter { !it.warmup }.sumOf { (it.weightKg ?: 0.0) * (it.reps ?: 0) })

    /** The UI summary of a local workout (ids are the local, negative ones). */
    fun summary(w: LocalWorkout, exercises: List<WoExercise>): WoSummary {
        val byId = exercises.associateBy { it.id }
        val groups = w.sets.groupBy { it.exerciseId }
        val end = w.finishedAt ?: w.sets.maxOfOrNull { it.doneAt } ?: w.startedAt
        return WoSummary(
            id = w.localId, startedAt = w.startedAt, finishedAt = w.finishedAt, title = w.title,
            minutes = minutes(w.startedAt, end), sets = w.sets.count { !it.warmup }, volume = volume(w.sets),
            prs = w.sets.count { it.pr.isNotEmpty() },
            blocks = groups.map { (eid, rows) ->
                val e = byId[eid]
                WoBlock(eid, e?.nameEn ?: "#$eid", e?.nameDe ?: "#$eid", e?.kind ?: "weight", rows.map { woSet(it, w.localId) }, e?.key.orEmpty())
            },
            templateId = w.templateId, templateRev = w.templateRev,
        )
    }

    fun listItem(w: LocalWorkout, exercises: List<WoExercise>): WoListItem {
        val byId = exercises.associateBy { it.id }
        val ex = w.sets.map { it.exerciseId }.distinct().mapNotNull { byId[it] }
        val s = summary(w, exercises)
        return WoListItem(w.localId, w.startedAt, w.title, ex.map { it.nameEn }, ex.map { it.nameDe }, s.sets, s.volume, s.minutes, s.prs > 0)
    }

    /** Chart points of one exercise from local (not yet synced) workouts. */
    fun points(exerciseId: Int, workouts: List<LocalWorkout>): List<WoPoint> = workouts.mapNotNull { w ->
        val rows = w.sets.filter { it.exerciseId == exerciseId }
        if (rows.isEmpty()) return@mapNotNull null
        val work = rows.filter { !it.warmup }.ifEmpty { rows }
        WoPoint(
            workoutId = w.localId, date = rows.first().doneAt.take(10),
            topWeight = work.mapNotNull { it.weightKg?.takeIf { k -> k > 0 } }.maxOrNull(),
            e1rm = work.mapNotNull { e1rm(it.weightKg, it.reps) }.maxOrNull(),
            volume = volume(rows), bestReps = work.maxOfOrNull { it.reps ?: 0 }?.takeIf { it > 0 },
            bestSeconds = work.maxOfOrNull { it.seconds ?: 0 }?.takeIf { it > 0 }, sets = rows.count { !it.warmup },
            pr = rows.any { it.pr.isNotEmpty() }, rows = rows.map { woSet(it, w.localId) },
        )
    }

    /** Body of `POST /workouts/sync`: the whole workout, idempotent by its and its sets' client ids. */
    fun syncBody(w: LocalWorkout, custom: (Int) -> WoExercise? = { null }): JSONObject = JSONObject().apply {
        put("client_id", w.cid)
        put("started_at", w.startedAt)
        w.finishedAt?.let { put("finished_at", it) }
        if (w.title.isNotBlank()) put("title", w.title)
        w.templateId?.let { put("template_id", it) }
        put("sets", JSONArray(w.sets.sortedBy { it.doneAt }.map { s ->
            JSONObject().apply {
                put("client_id", s.cid)
                put("exercise_id", s.exerciseId)
                // a custom exercise made offline has no server id yet: the server creates it by name
                if (s.exerciseId < 0) custom(s.exerciseId)?.let { put("exercise", JSONObject().put("name", it.nameEn).put("kind", it.kind).apply { if (it.muscle.isNotEmpty()) put("muscle", it.muscle); if (it.equipment.isNotEmpty()) put("equipment", it.equipment) }) }
                s.weightKg?.let { put("weight_kg", it) }
                s.reps?.let { put("reps", it) }
                s.seconds?.let { put("seconds", it) }
                s.metres?.let { put("metres", it) }
                s.speedKmh?.let { put("speed_kmh", it) }
                s.inclinePct?.let { put("incline_pct", it) }
                s.level?.let { put("level", it) }
                s.targetReps?.let { put("target_reps", it) }
                s.targetWeight?.let { put("target_weight", it) }
                s.superset?.let { put("superset", it) }
                if (s.warmup) put("warmup", true)
                put("done_at", s.doneAt)
            }
        }))
        if (w.deleted.isNotEmpty()) put("deleted", JSONArray(w.deleted))
        if (w.saveTemplate.isNotBlank()) put("save_template", w.saveTemplate)
    }

    /** [w] with exercise [from] (a local, negative id) replaced by the server's [to]. */
    fun remapExercise(w: LocalWorkout, from: Int, to: Int): LocalWorkout = w.copy(
        sets = w.sets.map { if (it.exerciseId == from) it.copy(exerciseId = to) else it },
        order = w.order.map { if (it == from) to else it }.distinct(),
        planned = w.planned.mapKeys { (k, _) -> if (k == from) to else k },
        last = w.last.mapKeys { (k, _) -> if (k == from) to else k },
        plan = w.plan.mapKeys { (k, _) -> if (k == from) to else k }.mapValues { (k, v) -> if (k == to) v.copy(exerciseId = to) else v },
        notes = w.notes.mapKeys { (k, _) -> if (k == from) to else k },
    )

    fun discardBody(cid: String): JSONObject = JSONObject().put("client_id", cid).put("discard", true)

    /** The server's answer to a sync: its workout id, set ids and confirmed PR flags. */
    fun applySync(w: LocalWorkout, r: JSONObject): LocalWorkout {
        val wo = r.optJSONObject("workout") ?: return w
        val ids = r.optJSONObject("set_ids") ?: JSONObject()
        val prs = r.optJSONObject("prs") ?: JSONObject()
        return w.copy(
            serverId = wo.optInt("id").takeIf { it > 0 } ?: w.serverId,
            sets = w.sets.map { s ->
                if (!ids.has(s.cid)) s
                else s.copy(
                    serverId = ids.optInt(s.cid), prConfirmed = true,
                    pr = prs.optJSONArray(s.cid)?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty(),
                )
            },
        )
    }

    // -- JSON (local store and pack) ----------------------------------------------------------------
    private fun dbl(o: JSONObject, k: String): Double? = if (!o.has(k) || o.isNull(k)) null else o.optDouble(k)
    private fun int(o: JSONObject, k: String): Int? = if (!o.has(k) || o.isNull(k)) null else o.optInt(k)
    private fun lng(o: JSONObject, k: String): Long? = if (!o.has(k) || o.isNull(k)) null else o.optLong(k)
    private fun str(o: JSONObject, k: String): String? = if (!o.has(k) || o.isNull(k)) null else o.optString(k)
    private fun objs(a: JSONArray?): List<JSONObject> = if (a == null) emptyList() else (0 until a.length()).mapNotNull { a.optJSONObject(it) }
    private fun strs(a: JSONArray?): List<String> = if (a == null) emptyList() else (0 until a.length()).map { a.optString(it) }

    fun draftJson(d: Draft): JSONObject = JSONObject().apply {
        d.weightKg?.let { put("weight_kg", it) }
        d.reps?.let { put("reps", it) }
        d.seconds?.let { put("seconds", it) }
        d.metres?.let { put("metres", it) }
        d.speedKmh?.let { put("speed_kmh", it) }
        d.inclinePct?.let { put("incline_pct", it) }
        d.level?.let { put("level", it) }
    }

    fun draft(o: JSONObject) = Draft(dbl(o, "weight_kg"), int(o, "reps"), int(o, "seconds"), dbl(o, "metres"), dbl(o, "speed_kmh"), dbl(o, "incline_pct"), dbl(o, "level"))

    fun woSetJson(s: WoSet): JSONObject = JSONObject().apply {
        put("id", s.id); put("workout_id", s.workoutId); put("exercise_id", s.exerciseId)
        s.weightKg?.let { put("weight_kg", it) }
        s.reps?.let { put("reps", it) }
        s.seconds?.let { put("seconds", it) }
        s.metres?.let { put("metres", it) }
        s.speedKmh?.let { put("speed_kmh", it) }
        s.inclinePct?.let { put("incline_pct", it) }
        s.level?.let { put("level", it) }
        put("warmup", s.warmup); put("done_at", s.doneAt)
    }

    fun setJson(s: LocalSet): JSONObject = JSONObject().apply {
        put("cid", s.cid); put("local_id", s.localId); put("exercise_id", s.exerciseId)
        s.weightKg?.let { put("weight_kg", it) }
        s.reps?.let { put("reps", it) }
        s.seconds?.let { put("seconds", it) }
        s.metres?.let { put("metres", it) }
        s.speedKmh?.let { put("speed_kmh", it) }
        s.inclinePct?.let { put("incline_pct", it) }
        s.level?.let { put("level", it) }
        s.targetReps?.let { put("target_reps", it) }
        s.targetWeight?.let { put("target_weight", it) }
        s.superset?.let { put("superset", it) }
        put("warmup", s.warmup); put("done_at", s.doneAt)
        s.serverId?.let { put("server_id", it) }
        put("pr", JSONArray(s.pr)); put("pr_confirmed", s.prConfirmed)
    }

    fun set(o: JSONObject) = LocalSet(
        o.optString("cid"), o.optInt("local_id"), o.optInt("exercise_id"), dbl(o, "weight_kg"), int(o, "reps"),
        int(o, "seconds"), dbl(o, "metres"), o.optBoolean("warmup"), o.optString("done_at"), int(o, "server_id"),
        strs(o.optJSONArray("pr")), o.optBoolean("pr_confirmed"),
        dbl(o, "speed_kmh"), dbl(o, "incline_pct"), dbl(o, "level"), int(o, "target_reps"), dbl(o, "target_weight"), str(o, "superset"),
    )

    fun toJson(w: LocalWorkout): JSONObject = JSONObject().apply {
        put("cid", w.cid); put("local_id", w.localId); put("started_at", w.startedAt)
        w.finishedAt?.let { put("finished_at", it) }
        put("title", w.title)
        w.templateId?.let { put("template_id", it) }
        put("sets", JSONArray(w.sets.map(::setJson)))
        put("deleted", JSONArray(w.deleted))
        put("order", JSONArray(w.order))
        put("planned", JSONObject().apply { w.planned.forEach { (k, v) -> put(k.toString(), JSONArray(v.map(::draftJson))) } })
        put("last", JSONObject().apply { w.last.forEach { (k, v) -> put(k.toString(), JSONArray(v.map(::woSetJson))) } })
        w.serverId?.let { put("server_id", it) }
        put("save_template", w.saveTemplate)
        w.restEndMs?.let { put("rest_end_ms", it) }
        w.templateRev?.let { put("template_rev", it) }
        if (w.plan.isNotEmpty()) put("plan", PlanLogic.itemsJson(w.plan.values.toList()))
        if (w.notes.isNotEmpty()) put("notes", JSONObject().apply { w.notes.forEach { (k, v) -> put(k.toString(), v) } })
    }

    private fun intKeys(o: JSONObject?): List<Pair<Int, String>> =
        o?.keys()?.asSequence()?.mapNotNull { k -> k.toIntOrNull()?.let { it to k } }?.toList().orEmpty()

    fun fromJson(o: JSONObject) = LocalWorkout(
        cid = o.optString("cid"), localId = o.optInt("local_id"), startedAt = o.optString("started_at"),
        finishedAt = str(o, "finished_at"), title = o.optString("title"), templateId = int(o, "template_id"),
        sets = objs(o.optJSONArray("sets")).map(::set), deleted = strs(o.optJSONArray("deleted")),
        order = o.optJSONArray("order")?.let { a -> (0 until a.length()).map { a.optInt(it) } }.orEmpty(),
        planned = o.optJSONObject("planned").let { p -> intKeys(p).associate { (id, k) -> id to objs(p!!.optJSONArray(k)).map(::draft) } },
        last = o.optJSONObject("last").let { p -> intKeys(p).associate { (id, k) -> id to WorkoutParse.sets(p!!.optJSONArray(k)) } },
        serverId = int(o, "server_id"), saveTemplate = o.optString("save_template"), restEndMs = lng(o, "rest_end_ms"),
        plan = PlanParse.items(o.optJSONArray("plan")).associateBy { it.exerciseId }, templateRev = int(o, "template_rev"),
        notes = o.optJSONObject("notes").let { n -> intKeys(n).associate { (id, k) -> id to n!!.optString(k) } },
    )

    fun records(o: JSONObject) = WoRecords(
        o.optDouble("weight_kg", 0.0), o.optDouble("e1rm", 0.0), o.optInt("reps"), o.optInt("seconds"), o.optDouble("metres", 0.0),
        o.optJSONArray("reps_at")?.let { a -> (0 until a.length()).mapNotNull { a.optJSONArray(it) }.associate { it.optDouble(0) to it.optInt(1) } }.orEmpty(),
    )

    fun pack(o: JSONObject) = WoPack(
        unit = o.optString("unit", "kg"), sharePartner = o.optBoolean("share_partner"), restSeconds = o.optInt("rest_seconds", 120),
        exercises = WorkoutParse.exercises(o), templates = WorkoutParse.templates(o),
        last = o.optJSONObject("last").let { p -> intKeys(p).associate { (id, k) -> id to WorkoutParse.sets(p!!.optJSONArray(k)) } },
        records = o.optJSONObject("records").let { p -> intKeys(p).associate { (id, k) -> id to records(p!!.getJSONObject(k)) } },
    )
}

/**
 * The phone's own workout data, one JSON file: the active session (survives an app restart) and finished
 * workouts not yet confirmed by the server. Every write goes to disk at once.
 */
class LocalWorkoutStore(private val file: File) {
    private var active: LocalWorkout? = null
    private var pending: List<LocalWorkout> = emptyList()
    private var nextId = -1
    private var loaded = false

    @Synchronized
    fun active(): LocalWorkout? = load().let { active }

    /** Finished workouts waiting for the server, oldest first. */
    @Synchronized
    fun pending(): List<LocalWorkout> = load().let { pending }

    @Synchronized
    fun setActive(w: LocalWorkout?) {
        load()
        active = w
        save()
    }

    @Synchronized
    fun putPending(w: LocalWorkout) {
        load()
        pending = pending.filter { it.cid != w.cid } + w
        save()
    }

    @Synchronized
    fun removePending(cid: String) {
        load()
        pending = pending.filter { it.cid != cid }
        save()
    }

    /** The workout with client id [cid] (active or pending), or null. */
    @Synchronized
    fun find(cid: String): LocalWorkout? = load().let { active?.takeIf { it.cid == cid } ?: pending.firstOrNull { it.cid == cid } }

    /** Replace the workout with the same client id wherever it is (active or pending). */
    @Synchronized
    fun update(w: LocalWorkout) {
        load()
        if (active?.cid == w.cid) active = w
        else if (pending.any { it.cid == w.cid }) pending = pending.map { if (it.cid == w.cid) w else it } else return
        save()
    }

    /** A fresh negative id for a local workout or set (stored, so it stays unique across restarts). */
    @Synchronized
    fun newLocalId(): Int {
        load()
        val id = nextId
        nextId = if (nextId <= Int.MIN_VALUE + 1) -1 else nextId - 1
        save()
        return id
    }

    @Synchronized
    fun clear() {
        active = null
        pending = emptyList()
        loaded = true
        file.delete()
    }

    private fun load() {
        if (loaded) return
        loaded = true
        runCatching {
            if (!file.exists()) return
            val o = JSONObject(file.readText())
            active = o.optJSONObject("active")?.let(WorkoutOffline::fromJson)
            pending = o.optJSONArray("pending")?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it)?.let(WorkoutOffline::fromJson) } }.orEmpty()
            nextId = o.optInt("next_id", -1).coerceAtMost(-1)
        }
    }

    private fun save() {
        val o = JSONObject()
        active?.let { o.put("active", WorkoutOffline.toJson(it)) }
        o.put("pending", JSONArray(pending.map(WorkoutOffline::toJson)))
        o.put("next_id", nextId)
        writeAtomic(file, o.toString())
    }
}

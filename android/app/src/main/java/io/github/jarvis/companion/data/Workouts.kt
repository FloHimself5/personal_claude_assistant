package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import kotlin.math.max
import kotlin.math.roundToInt

/** Gym log (`/workouts/...`, `features.workouts`; docs/app-api.md "Workouts"). Weights are kg on the wire. */
data class WoExercise(val id: Int, val key: String, val nameEn: String, val nameDe: String, val kind: String, val custom: Boolean, val muscle: String = "", val equipment: String = "") {
    fun name(de: Boolean) = if (de) nameDe else nameEn
}

data class WoSet(
    val id: Int,
    val workoutId: Int,
    val exerciseId: Int,
    val weightKg: Double?,
    val reps: Int?,
    val seconds: Int?,
    val metres: Double?,
    val warmup: Boolean,
    val doneAt: String,
    val pr: List<String> = emptyList(),
    val speedKmh: Double? = null,
    val inclinePct: Double? = null,
    val level: Double? = null,
    val targetReps: Int? = null,
    val targetWeight: Double? = null,
    val superset: String? = null,
)

data class WoBlock(val exerciseId: Int, val nameEn: String, val nameDe: String, val kind: String, val sets: List<WoSet>, val key: String = "") {
    fun name(de: Boolean) = if (de) nameDe else nameEn
}

data class WoSummary(
    val id: Int,
    val startedAt: String,
    val finishedAt: String?,
    val title: String,
    val minutes: Int,
    val sets: Int,
    val volume: Double,
    val prs: Int,
    val blocks: List<WoBlock>,
    val templateId: Int? = null,
    val templateRev: Int? = null,
    /** The server's next-weight proposals (workouts started from a type; empty otherwise). */
    val proposals: List<WoProposal> = emptyList(),
)

data class WoWeek(val week: String, val sessions: Int, val sets: Int, val volume: Double, val prs: List<String> = emptyList())

data class WoTemplate(
    val id: Int,
    val name: String,
    val exercisesEn: List<String>,
    val exercisesDe: List<String>,
    val items: List<Pair<Int, List<Draft>>>,
    val note: String = "",
    val rev: Int = 0,
    val archived: Boolean = false,
    /** Local ISO time of the last finished workout of this type, or null. */
    val lastDone: String? = null,
    /** The v2 plan: one entry per exercise with planned sets, rule, rest, note, superset. */
    val plan: List<PlanItem> = emptyList(),
    /** `{exercise_id: sets}` of the last workout of this type ("previous = same type"). */
    val previous: Map<Int, List<WoSet>> = emptyMap(),
) {
    fun exercises(de: Boolean) = if (de) exercisesDe else exercisesEn
}

data class WoListItem(
    val id: Int,
    val startedAt: String,
    val title: String,
    val exercisesEn: List<String>,
    val exercisesDe: List<String>,
    val sets: Int,
    val volume: Double,
    val minutes: Int,
    val pr: Boolean,
)

data class WoPoint(
    val workoutId: Int,
    val date: String,
    val topWeight: Double?,
    val e1rm: Double?,
    val volume: Double,
    val bestReps: Int?,
    val bestSeconds: Int?,
    val sets: Int,
    val pr: Boolean,
    val rows: List<WoSet> = emptyList(),
)

data class WoHistory(val exercise: WoExercise, val points: List<WoPoint>, val sessions: List<WoPoint>, val recordKg: Double?, val recordE1rm: Double?)

data class WoState(
    val unit: String,
    val sharePartner: Boolean,
    val restSeconds: Int,
    val active: WoSummary?,
    val week: WoWeek,
    val templates: List<WoTemplate>,
)

/** What the next set row is prefilled with (kg); also a template's planned set. */
data class Draft(
    val weightKg: Double? = null, val reps: Int? = null, val seconds: Int? = null, val metres: Double? = null,
    val speedKmh: Double? = null, val inclinePct: Double? = null, val level: Double? = null,
)

/** One row of an exercise in the active workout: done (a saved set) or still to do (ghost = last time's values). */
data class SetLine(val index: Int, val done: WoSet?, val ghost: Draft?)

enum class ChartMetric { WEIGHT, E1RM, VOLUME, REPS }

/** Chart-ready series: x and y in 0..1, PR flags, the y range in display units and the first/last dates. */
data class ChartData(val xs: List<Float>, val ys: List<Float>, val pr: List<Boolean>, val min: Double, val max: Double, val first: String, val last: String) {
    val empty get() = xs.isEmpty()
}

object WorkoutParse {
    private fun dbl(o: JSONObject, k: String): Double? = if (o.isNull(k) || !o.has(k)) null else o.optDouble(k)
    private fun int(o: JSONObject, k: String): Int? = if (o.isNull(k) || !o.has(k)) null else o.optInt(k)
    private fun strs(a: JSONArray?): List<String> = if (a == null) emptyList() else (0 until a.length()).map { a.optString(it) }
    private fun objs(a: JSONArray?): List<JSONObject> = if (a == null) emptyList() else (0 until a.length()).mapNotNull { a.optJSONObject(it) }

    fun exercise(o: JSONObject) = WoExercise(o.optInt("id"), o.optString("key"), o.optString("name_en"), o.optString("name_de"), o.optString("kind", "weight"), o.optBoolean("custom"), o.optString("muscle"), o.optString("equipment"))

    fun exercises(o: JSONObject) = objs(o.optJSONArray("exercises")).map(::exercise)

    fun set(o: JSONObject) = WoSet(
        o.optInt("id"), o.optInt("workout_id"), o.optInt("exercise_id"), dbl(o, "weight_kg"), int(o, "reps"),
        int(o, "seconds"), dbl(o, "metres"), o.optBoolean("warmup"), o.optString("done_at"), strs(o.optJSONArray("pr")),
        dbl(o, "speed_kmh"), dbl(o, "incline_pct"), dbl(o, "level"),
        int(o, "target_reps"), dbl(o, "target_weight"), if (!o.has("superset") || o.isNull("superset")) null else o.optString("superset").ifBlank { null },
    )

    fun sets(a: JSONArray?) = objs(a).map(::set)

    fun summary(o: JSONObject) = WoSummary(
        o.optInt("id"), o.optString("started_at"), if (o.isNull("finished_at")) null else o.optString("finished_at"),
        o.optString("title"), o.optInt("minutes"), o.optInt("sets"), o.optDouble("volume", 0.0), o.optInt("prs"),
        objs(o.optJSONArray("exercises")).map {
            WoBlock(it.optInt("exercise_id"), it.optString("name"), it.optString("name_de"), it.optString("kind", "weight"), sets(it.optJSONArray("sets")), it.optString("key"))
        },
        int(o, "template_id"), int(o, "template_rev"), PlanParse.proposals(o.optJSONArray("proposals")),
    )

    fun week(o: JSONObject?) = WoWeek(o?.optString("week").orEmpty(), o?.optInt("sessions") ?: 0, o?.optInt("sets") ?: 0, o?.optDouble("volume", 0.0) ?: 0.0, strs(o?.optJSONArray("prs")))

    private fun draft(o: JSONObject) = Draft(dbl(o, "weight_kg"), int(o, "reps"), int(o, "seconds"), dbl(o, "metres"), dbl(o, "speed_kmh"), dbl(o, "incline_pct"), dbl(o, "level"))

    fun template(o: JSONObject) = WoTemplate(
        o.optInt("id"), o.optString("name"), strs(o.optJSONArray("exercises")), strs(o.optJSONArray("exercises_de")),
        objs(o.optJSONArray("items")).map { it.optInt("exercise_id") to objs(it.optJSONArray("sets")).map(::draft) },
        o.optString("note"), o.optInt("rev"), o.optBoolean("archived"), if (!o.has("last_done") || o.isNull("last_done")) null else o.optString("last_done").ifBlank { null },
        PlanParse.items(o.optJSONArray("items")),
        o.optJSONObject("previous").let { p -> p?.keys()?.asSequence()?.mapNotNull { k -> k.toIntOrNull()?.let { id -> id to sets(p.optJSONArray(k)) } }?.toMap().orEmpty() },
    )

    fun templates(o: JSONObject) = objs(o.optJSONArray("templates")).map(::template)

    fun state(o: JSONObject) = WoState(
        o.optString("unit", "kg"), o.optBoolean("share_partner"), o.optInt("rest_seconds", 120),
        o.optJSONObject("active")?.let(::summary), week(o.optJSONObject("week")), templates(o),
    )

    fun list(o: JSONObject) = objs(o.optJSONArray("workouts")).map {
        WoListItem(
            it.optInt("id"), it.optString("started_at"), it.optString("title"), strs(it.optJSONArray("exercises")),
            strs(it.optJSONArray("exercises_de")), it.optInt("sets"), it.optDouble("volume", 0.0), it.optInt("minutes"), it.optBoolean("pr"),
        )
    }

    private fun point(o: JSONObject) = WoPoint(
        o.optInt("workout_id"), o.optString("date"), dbl(o, "top_weight"), dbl(o, "e1rm"), o.optDouble("volume", 0.0),
        int(o, "best_reps"), int(o, "best_seconds"), o.optInt("sets"), o.optBoolean("pr"), sets(o.optJSONArray("rows")),
    )

    fun history(o: JSONObject): WoHistory {
        val rec = o.optJSONObject("records") ?: JSONObject()
        return WoHistory(
            exercise(o.getJSONObject("exercise")), objs(o.optJSONArray("points")).map(::point),
            objs(o.optJSONArray("sessions")).map(::point), dbl(rec, "weight_kg"), dbl(rec, "e1rm"),
        )
    }

    fun weeks(o: JSONObject) = objs(o.optJSONArray("weeks")).map(::week)

    fun lastSets(o: JSONObject) = sets(o.optJSONArray("sets"))

    /** `POST /workouts/start` -> (workout, planned exercises: id -> (template sets, last time's sets)). */
    fun started(o: JSONObject): Pair<WoSummary, List<Triple<WoExercise, List<Draft>, List<WoSet>>>> =
        summary(o.getJSONObject("workout")) to objs(o.optJSONArray("plan")).map {
            Triple(exercise(it.getJSONObject("exercise")), objs(it.optJSONArray("sets")).map(::draft), sets(it.optJSONArray("last")))
        }
}

/** Pure helpers for the Training screens (unit tested). */
object WorkoutLogic {
    const val LB = 0.45359237

    /** The template to suggest next: the one after the template last trained (matched by title, `recent` newest first); else the first. */
    fun nextTemplate(templates: List<WoTemplate>, recent: List<WoListItem>): WoTemplate? {
        if (templates.isEmpty()) return null
        val lastIdx = recent.firstNotNullOfOrNull { r -> templates.indexOfFirst { it.name.equals(r.title, ignoreCase = true) }.takeIf { it >= 0 } }
        return templates[((lastIdx ?: -1) + 1) % templates.size]
    }

    /** The exercise shown in focus mode: the picked one when still in the workout, else the first without a logged set, else the last. */
    fun focusId(order: List<Int>, picked: Int?, doneIds: Set<Int>): Int? =
        if (picked != null && picked in order) picked else order.firstOrNull { it !in doneIds } ?: order.lastOrNull()

    /** Sessions that set a personal record, newest first (the Records segment). */
    fun recordSessions(list: List<WoListItem>): List<WoListItem> = list.filter { it.pr }

    fun toUnit(kg: Double, unit: String) = if (unit == "lb") kg / LB else kg

    fun toKg(v: Double, unit: String) = if (unit == "lb") v * LB else v

    /** Stepper size in the display unit: 2.5 kg or 5 lb. */
    fun step(unit: String) = if (unit == "lb") 5.0 else 2.5

    private fun trim(v: Double): String = if (v == v.roundToInt().toDouble()) v.roundToInt().toString() else "%.2f".format(java.util.Locale.ROOT, v).trimEnd('0').trimEnd('.')

    /** "60 kg", "62.5 kg", "135 lb" (kg to the nearest 0.25, lb to the nearest whole). */
    fun fmtWeight(kg: Double?, unit: String): String {
        if (kg == null) return ""
        val v = toUnit(kg, unit)
        val r = if (unit == "lb") v.roundToInt().toDouble() else (v * 4).roundToInt() / 4.0
        return "${trim(r)} $unit"
    }

    /** The number in the weight field (no unit). */
    fun weightField(kg: Double?, unit: String): String = fmtWeight(kg, unit).substringBefore(' ')

    /** One stepper tap: [dir] +1 / -1 in steps of [step], snapped to that grid, never below 0. Returns kg. */
    fun stepWeight(kg: Double?, unit: String, dir: Int): Double {
        val s = step(unit)
        val cur = toUnit(kg ?: 0.0, unit)
        val next = if (dir > 0) kotlin.math.floor(cur / s + 1e-9) * s + s else kotlin.math.ceil(cur / s - 1e-9) * s - s
        return toKg(max(0.0, next), unit).let { (it * 1000).roundToInt() / 1000.0 }
    }

    fun stepReps(reps: Int?, dir: Int): Int = max(0, (reps ?: 0) + dir)

    fun stepSeconds(sec: Int?, dir: Int): Int = max(0, (sec ?: 0) + dir * 15)

    fun draftOf(s: WoSet) = Draft(s.weightKg, s.reps, s.seconds, s.metres, s.speedKmh, s.inclinePct, s.level)

    /**
     * Rows of one exercise in the active workout: the saved sets first, then ghost rows for the rest of what last
     * time (or the template) had. Ghost i = last time's working set i, or the template's planned set i.
     */
    fun lines(done: List<WoSet>, last: List<WoSet>, planned: List<Draft> = emptyList()): List<SetLine> {
        val lastWork = last.filter { !it.warmup }.map(::draftOf)
        val plan = if (planned.isNotEmpty()) planned else lastWork
        val total = max(done.size, plan.size)
        return (0 until total).map { i ->
            val d = done.getOrNull(i)
            SetLine(i, d, if (d == null) plan.getOrNull(i) ?: lastWork.getOrNull(i) else null)
        }
    }

    /** What the next set is prefilled with: today's last working set, else the next ghost row, else last time's top set. */
    fun nextDraft(done: List<WoSet>, last: List<WoSet>, planned: List<Draft> = emptyList()): Draft {
        done.lastOrNull { !it.warmup }?.let { return draftOf(it) } // a change made today carries to the next set
        lines(done, last, planned).firstOrNull { it.done == null }?.ghost?.let { return it }
        return last.filter { !it.warmup }.maxByOrNull { it.weightKg ?: 0.0 }?.let(::draftOf) ?: Draft()
    }

    /** "60 × 8", "3×" style ghost/done text for a row. */
    fun rowText(d: Draft, unit: String): String = baseRowText(d, unit) + cardioText(d)

    /** " · 11 km/h · 5 % incline · level 4" for the cardio numbers a row carries (empty for older servers). */
    fun cardioText(d: Draft): String = buildString {
        d.speedKmh?.let { append(" · ${trim(it)} km/h") }
        d.inclinePct?.let { append(" · ${trim(it)} % incline") }
        d.level?.let { append(" · level ${trim(it)}") }
    }

    private fun baseRowText(d: Draft, unit: String): String = when {
        d.reps != null && d.weightKg != null && d.weightKg > 0 -> "${weightField(d.weightKg, unit)} × ${d.reps}"
        d.reps != null -> "× ${d.reps}"
        d.seconds != null -> clock(d.seconds)
        d.metres != null -> "${trim(d.metres)} m"
        else -> ""
    }

    /** "1:45" for a rest countdown or a timed set. */
    fun clock(seconds: Int): String = "%d:%02d".format(java.util.Locale.ROOT, max(0, seconds) / 60, max(0, seconds) % 60)

    /** Elapsed time of a running workout as "42:10" or "1:05:09" (from its local `startedAt` stamp); null when it cannot be read. */
    fun elapsed(startedAt: String, nowMs: Long, zone: java.time.ZoneId = java.time.ZoneId.systemDefault()): String? {
        val start = runCatching { java.time.LocalDateTime.parse(startedAt.take(19)).atZone(zone).toInstant().toEpochMilli() }.getOrNull() ?: return null
        val s = max(0L, (nowMs - start) / 1000).toInt()
        return if (s >= 3600) "%d:%02d:%02d".format(java.util.Locale.ROOT, s / 3600, s / 60 % 60, s % 60) else clock(s)
    }

    fun restLeft(endMs: Long?, nowMs: Long): Int = if (endMs == null) 0 else max(0, ((endMs - nowMs + 999) / 1000).toInt())

    /** "9.8 t" or "640 kg" (lb: "21,600 lb"). */
    fun fmtVolume(kg: Double, unit: String): String =
        if (unit == "lb") "%,d lb".format(java.util.Locale.ROOT, (kg / LB).roundToInt())
        else if (kg >= 1000) "${trim((kg / 100).roundToInt() / 10.0)} t" else "${trim(kg.roundToInt().toDouble())} kg"

    fun value(p: WoPoint, m: ChartMetric, unit: String): Double? = when (m) {
        ChartMetric.WEIGHT -> p.topWeight?.let { toUnit(it, unit) }
        ChartMetric.E1RM -> p.e1rm?.let { toUnit(it, unit) }
        ChartMetric.VOLUME -> toUnit(p.volume, unit).takeIf { it > 0 }
        ChartMetric.REPS -> (p.bestReps ?: p.bestSeconds)?.toDouble()
    }

    /** Points (oldest first) -> normalized chart series; x by date so gaps show, y padded 10 % (min..max in unit). */
    fun chart(points: List<WoPoint>, m: ChartMetric, unit: String): ChartData {
        val vals = points.mapNotNull { p -> value(p, m, unit)?.let { p to it } }
        if (vals.isEmpty()) return ChartData(emptyList(), emptyList(), emptyList(), 0.0, 0.0, "", "")
        val days = vals.map { LocalDate.parse(it.first.date).toEpochDay() }
        val d0 = days.min()
        val span = (days.max() - d0).coerceAtLeast(1)
        val lo = vals.minOf { it.second }
        val hi = vals.maxOf { it.second }
        val pad = ((hi - lo) * 0.1).takeIf { it > 0 } ?: max(1.0, hi * 0.05)
        val min = max(0.0, lo - pad)
        val max = hi + pad
        return ChartData(
            xs = if (vals.size == 1) listOf(0.5f) else days.map { ((it - d0).toFloat() / span) },
            ys = vals.map { ((it.second - min) / (max - min)).toFloat() },
            pr = vals.map { it.first.pr },
            min = min, max = max, first = vals.first().first.date, last = vals.last().first.date,
        )
    }

    /** Bars 0..1 for sessions per week and the volume line 0..1 (same scale per series). */
    fun weekBars(weeks: List<WoWeek>): Pair<List<Float>, List<Float>> {
        val ms = weeks.maxOfOrNull { it.sessions }?.coerceAtLeast(1) ?: 1
        val mv = weeks.maxOfOrNull { it.volume }?.takeIf { it > 0 } ?: 1.0
        return weeks.map { it.sessions.toFloat() / ms } to weeks.map { (it.volume / mv).toFloat() }
    }

    /** Body of `POST /workouts/{id}/sets` for a ticked row. */
    fun setBody(exerciseId: Int, d: Draft, clientId: String, warmup: Boolean = false): JSONObject = JSONObject().apply {
        put("exercise_id", exerciseId)
        d.weightKg?.let { put("weight_kg", it) }
        d.reps?.let { put("reps", it) }
        d.seconds?.let { put("seconds", it) }
        d.metres?.let { put("metres", it) }
        d.speedKmh?.let { put("speed_kmh", it) }
        d.inclinePct?.let { put("incline_pct", it) }
        d.level?.let { put("level", it) }
        if (warmup) put("warmup", true)
        put("client_id", clientId)
    }

    /** A set can be saved when it has an amount (reps, seconds or metres) above 0. */
    fun canTick(d: Draft): Boolean = (d.reps ?: 0) > 0 || (d.seconds ?: 0) > 0 || (d.metres ?: 0.0) > 0.0
}

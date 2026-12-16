package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.roundToInt

/**
 * Workout types (templates v2, docs/app-api.md "Workout types"): the plan of one exercise is a list of planned sets, a
 * progression rule and a few extras. Pure Kotlin so the parsing, the editor rules and the plan-to-log mapping are unit tested.
 */
data class PlanSet(
    /** working | warmup | drop | failure; only `working` rows take part in progression. */
    val type: String = "working",
    val reps: Int? = null,
    val weightKg: Double? = null,
    val seconds: Int? = null,
    val metres: Double? = null,
) {
    val warmup get() = type == "warmup"
    fun draft() = Draft(weightKg, reps, seconds, metres)
}

data class PlanRule(
    /** none | linear | double */
    val kind: String = "none",
    val stepKg: Double = 2.5,
    val repMin: Int? = null,
    val repMax: Int? = null,
    val deloadAfter: Int = 3,
    val deloadPct: Int = 10,
    val fails: Int = 0,
)

data class PlanItem(
    val exerciseId: Int,
    val sets: List<PlanSet> = emptyList(),
    val rule: PlanRule = PlanRule(),
    val restS: Int? = null,
    val note: String = "",
    /** Superset group id (short string) or null. */
    val superset: String? = null,
)

/** One proposal of the server at the end of a workout (pre-ticked in the finish summary). */
data class WoProposal(
    val exerciseId: Int,
    val nameEn: String,
    val nameDe: String,
    val rule: String,
    /** increase | deload | miss | reps */
    val action: String,
    val reason: String,
    val fails: Int,
    val current: List<PlanSet>,
    val next: List<PlanSet>,
    val applied: Boolean,
) {
    fun name(de: Boolean) = if (de) nameDe.ifBlank { nameEn } else nameEn.ifBlank { nameDe }
}

/** One row of an exercise in the running workout: planned target, the same type's previous value, and the saved set once ticked. */
data class RunRow(val index: Int, val type: String, val target: Draft?, val previous: Draft?, val done: WoSet?) {
    val warmup get() = type == "warmup"
}

object PlanParse {
    private fun dbl(o: JSONObject, k: String): Double? = if (!o.has(k) || o.isNull(k)) null else o.optDouble(k)
    private fun int(o: JSONObject, k: String): Int? = if (!o.has(k) || o.isNull(k)) null else o.optInt(k)
    private fun objs(a: JSONArray?): List<JSONObject> = if (a == null) emptyList() else (0 until a.length()).mapNotNull { a.optJSONObject(it) }

    fun set(o: JSONObject) = PlanSet(o.optString("type", "working").ifBlank { "working" }, int(o, "reps"), dbl(o, "weight_kg"), int(o, "seconds"), dbl(o, "metres"))

    fun rule(o: JSONObject?): PlanRule {
        if (o == null) return PlanRule()
        return PlanRule(
            o.optString("kind", "none").ifBlank { "none" }, dbl(o, "step_kg") ?: 2.5, int(o, "rep_min"), int(o, "rep_max"),
            int(o, "deload_after") ?: 3, int(o, "deload_pct") ?: 10, int(o, "fails") ?: 0,
        )
    }

    fun item(o: JSONObject) = PlanItem(
        o.optInt("exercise_id"), objs(o.optJSONArray("sets")).map(::set), rule(o.optJSONObject("rule")),
        int(o, "rest_s"), o.optString("note"), if (!o.has("superset") || o.isNull("superset")) null else o.optString("superset").ifBlank { null },
    )

    fun items(a: JSONArray?) = objs(a).map(::item)

    fun proposal(o: JSONObject) = WoProposal(
        o.optInt("exercise_id"), o.optString("name"), o.optString("name_de"), o.optString("rule"), o.optString("action"),
        o.optString("reason"), o.optInt("fails"), objs(o.optJSONArray("current")).map(::set), objs(o.optJSONArray("next")).map(::set),
        o.optBoolean("applied"),
    )

    fun proposals(a: JSONArray?) = objs(a).map(::proposal)
}

object PlanLogic {
    const val DEFAULT_REST = 120
    val STEPS = listOf(1.25, 2.5, 5.0)

    // -- JSON for the write bodies ----------------------------------------------------------------
    fun setJson(s: PlanSet): JSONObject = JSONObject().apply {
        put("type", s.type)
        s.reps?.let { put("reps", it) }
        s.weightKg?.let { put("weight_kg", it) }
        s.seconds?.let { put("seconds", it) }
        s.metres?.let { put("metres", it) }
    }

    fun ruleJson(r: PlanRule): JSONObject = JSONObject().apply {
        put("kind", r.kind)
        if (r.kind != "none") put("step_kg", r.stepKg)
        if (r.kind == "linear") { put("deload_after", r.deloadAfter); put("deload_pct", r.deloadPct) }
        if (r.kind == "double") { r.repMin?.let { put("rep_min", it) }; r.repMax?.let { put("rep_max", it) } }
        put("fails", r.fails)
    }

    fun itemJson(i: PlanItem): JSONObject = JSONObject().apply {
        put("exercise_id", i.exerciseId)
        put("note", i.note)
        i.restS?.let { put("rest_s", it) }
        put("superset", i.superset ?: JSONObject.NULL)
        put("rule", ruleJson(i.rule))
        put("sets", JSONArray(i.sets.map(::setJson)))
    }

    fun itemsJson(items: List<PlanItem>) = JSONArray(items.map(::itemJson))

    /** Body of `PUT /workouts/templates/{id}`: [rev] is the revision the edit is based on. */
    fun putBody(rev: Int, name: String? = null, note: String? = null, items: List<PlanItem>? = null, archived: Boolean? = null): JSONObject =
        JSONObject().apply {
            put("rev", rev)
            name?.let { put("name", it) }
            note?.let { put("note", it) }
            items?.let { put("items", itemsJson(it)) }
            archived?.let { put("archived", it) }
        }

    /** The current type inside a 409 answer (`{error: "stale", template}`), from the exception message; null for anything else. */
    fun staleTemplate(message: String?): JSONObject? =
        runCatching { JSONObject(message ?: return null).takeIf { it.optString("error") == "stale" }?.optJSONObject("template") }.getOrNull()

    // -- editor rules ----------------------------------------------------------------------------
    fun working(sets: List<PlanSet>) = sets.filter { it.type == "working" }

    /** True when all working sets have the same reps and weight (one row edits all of them). */
    fun uniform(sets: List<PlanSet>): Boolean {
        val w = working(sets)
        return w.size <= 1 || w.all { it.reps == w[0].reps && it.weightKg == w[0].weightKg && it.seconds == w[0].seconds }
    }

    /** [count] working sets of [reps] x [kg] after the existing warm-ups. */
    fun uniformSets(sets: List<PlanSet>, count: Int, reps: Int?, kg: Double?, seconds: Int? = null): List<PlanSet> =
        sets.filter { it.warmup } + List(count.coerceAtLeast(1)) { PlanSet("working", reps, kg, seconds) }

    /** Editing the single row of "all working sets equal": reps/kg go to every working set, the count stays. */
    fun applyToWorking(sets: List<PlanSet>, reps: Int? = null, kg: Double? = null, seconds: Int? = null): List<PlanSet> =
        sets.map { if (it.type == "working") it.copy(reps = reps ?: it.reps, weightKg = kg ?: it.weightKg, seconds = seconds ?: it.seconds) else it }

    fun addWorking(sets: List<PlanSet>): List<PlanSet> {
        val last = sets.lastOrNull { it.type == "working" }
        return sets + (last?.copy() ?: PlanSet("working", 8, null))
    }

    fun addWarmup(sets: List<PlanSet>): List<PlanSet> {
        val firstW = sets.firstOrNull { it.type == "working" }
        val kg = firstW?.weightKg?.let { ((it * 0.5) / 2.5).roundToInt() * 2.5 }
        return listOf(PlanSet("warmup", firstW?.reps ?: 8, kg)) + sets
    }

    /** Quick patterns 3x8, 5x5, 4x10: working sets of [count] x [reps] with the current weight; warm-ups stay. */
    fun pattern(sets: List<PlanSet>, count: Int, reps: Int): List<PlanSet> {
        val kg = working(sets).firstOrNull()?.weightKg
        return uniformSets(sets, count, reps, kg)
    }

    fun <T> move(list: List<T>, from: Int, to: Int): List<T> {
        if (from !in list.indices || to !in list.indices || from == to) return list
        return list.toMutableList().apply { add(to, removeAt(from)) }
    }

    /** Next free superset id for a type's items ("a", "b", ...). */
    fun newSupersetId(items: List<PlanItem>): String = ('a'..'z').map { it.toString() }.first { id -> items.none { it.superset == id } }

    /** Pair the item at [index] with the next one as a superset, or take it out of its group when it is in one. */
    fun toggleSuperset(items: List<PlanItem>, index: Int): List<PlanItem> {
        val cur = items.getOrNull(index) ?: return items
        val next = items.getOrNull(index + 1)
        return when {
            cur.superset != null -> items.mapIndexed { i, x -> if (i == index) x.copy(superset = null) else x }
            next != null -> {
                val id = next.superset ?: newSupersetId(items)
                items.mapIndexed { i, x -> if (i == index || i == index + 1) x.copy(superset = id) else x }
            }
            else -> items
        }
    }

    // -- display ---------------------------------------------------------------------------------
    private fun trim(v: Double): String = if (v == v.roundToInt().toDouble()) v.roundToInt().toString() else "%.2f".format(java.util.Locale.ROOT, v).trimEnd('0').trimEnd('.')

    /**
     * Short form of the planned sets: "3 × 8 · 60 kg", "12 · 10 · 8 · 25/30/35 kg", "1 Aufw. + 3 × 8 · 60 kg".
     * [warmLabel] is the localized warm-up word, [bodyLabel] is shown instead of a weight when there is none.
     */
    fun shortSets(sets: List<PlanSet>, unit: String, warmLabel: String, bodyLabel: String = ""): String {
        if (sets.isEmpty()) return ""
        val warm = sets.count { it.warmup }
        val work = sets.filter { !it.warmup }
        val parts = mutableListOf<String>()
        if (warm > 0) parts += "$warm $warmLabel"
        if (work.isNotEmpty()) parts += workText(work, unit, bodyLabel)
        return parts.joinToString(" + ")
    }

    private fun workText(work: List<PlanSet>, unit: String, bodyLabel: String): String {
        val amount = { s: PlanSet -> s.reps?.toString() ?: s.seconds?.let { "${it}s" } ?: s.metres?.let { "${trim(it)} m" } ?: "?" }
        val kgs = work.map { it.weightKg?.takeIf { k -> k > 0 } }
        val allSame = work.all { amount(it) == amount(work[0]) && it.weightKg == work[0].weightKg }
        val w = { kg: Double? -> kg?.let { WorkoutLogic.fmtWeight(it, unit) } }
        return if (allSame) {
            val base = if (work.size == 1) amount(work[0]) else "${work.size} × ${amount(work[0])}"
            listOfNotNull(base, w(kgs[0]) ?: bodyLabel.ifBlank { null }).joinToString(" · ")
        } else {
            val reps = work.joinToString(" · ") { amount(it) }
            val weights = if (kgs.all { it == kgs[0] }) w(kgs[0]) else kgs.filterNotNull().takeIf { it.isNotEmpty() }?.let { l -> l.joinToString("/") { WorkoutLogic.weightField(it, unit) } + " $unit" }
            listOfNotNull(reps, weights ?: bodyLabel.ifBlank { null }).joinToString(" · ")
        }
    }

    /** "+2.5 kg" for linear, "8–12" for double, null for none (the UI localizes "fixed"). */
    fun ruleChip(r: PlanRule, unit: String): String? = when (r.kind) {
        "linear" -> "+" + WorkoutLogic.fmtWeight(r.stepKg, unit)
        "double" -> if (r.repMin != null && r.repMax != null) "${r.repMin}–${r.repMax}" else "+" + WorkoutLogic.fmtWeight(r.stepKg, unit)
        else -> null
    }

    /** Which proposals are ticked at first: all that are not applied yet. */
    fun initialSelection(p: List<WoProposal>): Set<Int> = p.filter { !it.applied }.map { it.exerciseId }.toSet()

    fun toggle(sel: Set<Int>, id: Int): Set<Int> = if (id in sel) sel - id else sel + id

    /** Body of `POST /workouts/{id}/apply`. */
    fun applyBody(ids: Collection<Int>): JSONObject = JSONObject().put("exercise_ids", JSONArray(ids.toList()))

    /** The type's items with the proposal's `next` rows and rule `fails` taken over (what the server's apply does; for the offline cache). */
    fun applyLocal(items: List<PlanItem>, proposals: List<WoProposal>, ids: Set<Int>): List<PlanItem> = items.map { item ->
        val p = proposals.firstOrNull { it.exerciseId == item.exerciseId && it.exerciseId in ids } ?: return@map item
        item.copy(sets = p.next, rule = item.rule.copy(fails = p.fails))
    }
}

/** Plan to log mapping of the running workout. */
object RunLogic {
    /**
     * Rows of one exercise: one per planned set (or per working set of the previous session of the same type when there is no plan),
     * saved sets on top in order, plus [extra] added rows. Previous values align by kind (warm-up / working) and position.
     */
    fun rows(item: PlanItem?, done: List<WoSet>, previous: List<WoSet>, extra: Int = 0): List<RunRow> {
        val prevWork = previous.filter { !it.warmup }.map(WorkoutLogic::draftOf)
        val prevWarm = previous.filter { it.warmup }.map(WorkoutLogic::draftOf)
        val plan: List<PlanSet> = item?.sets?.takeIf { it.isNotEmpty() }
            ?: previous.filter { !it.warmup }.map { PlanSet("working", it.reps, it.weightKg, it.seconds, it.metres) }
        val total = maxOf(done.size, plan.size + extra)
        var warmSeen = 0
        var workSeen = 0
        return (0 until total).map { i ->
            val p = plan.getOrNull(i)
            val d = done.getOrNull(i)
            val type = p?.type ?: if (d?.warmup == true) "warmup" else "working"
            val prev = if (type == "warmup") prevWarm.getOrNull(warmSeen++) else prevWork.getOrNull(workSeen++)
            RunRow(i, type, p?.draft(), prev, d)
        }
    }

    /** What a tick on [row] logs: the target values, else last session's, else [carry] (the last set done today); cardio numbers come from last time. */
    fun tickDraft(row: RunRow, carry: Draft?): Draft {
        val base = row.target?.takeIf { WorkoutLogic.canTick(it) } ?: row.previous ?: carry ?: Draft()
        val prev = row.previous
        return base.copy(speedKmh = base.speedKmh ?: prev?.speedKmh, inclinePct = base.inclinePct ?: prev?.inclinePct, level = base.level ?: prev?.level)
    }

    /** The set a tick on [row] saves: values from [d], the plan target and the superset group attached. */
    fun tickSet(cid: String, localId: Int, exerciseId: Int, row: RunRow, d: Draft, item: PlanItem?, at: String): LocalSet = LocalSet(
        cid, localId, exerciseId, d.weightKg, d.reps, d.seconds, d.metres, row.warmup, at,
        speedKmh = d.speedKmh, inclinePct = d.inclinePct, level = d.level,
        targetReps = row.target?.reps, targetWeight = row.target?.weightKg, superset = item?.superset,
    )

    /** Rest seconds after a set of [item]: its own, else [default]; none before a drop set. */
    fun restAfter(item: PlanItem?, nextType: String?, default: Int): Int =
        if (nextType == "drop") 0 else item?.restS?.takeIf { it > 0 } ?: default

    /** Display groups: neighbours with the same superset id are one group. */
    fun groups(order: List<Int>, items: Map<Int, PlanItem>): List<List<Int>> {
        val out = mutableListOf<MutableList<Int>>()
        var lastSs: String? = null
        for (id in order) {
            val ss = items[id]?.superset
            if (ss != null && ss == lastSs && out.isNotEmpty()) out.last().add(id) else out += mutableListOf(id)
            lastSs = ss
        }
        return out
    }

    /** (done rows, all rows) over the given exercises. */
    fun progress(rows: Collection<List<RunRow>>): Pair<Int, Int> = rows.sumOf { r -> r.count { it.done != null } } to rows.sumOf { it.size }
}

/** A type edited on the phone, not yet confirmed by the server ([synced] = the server answered; it stays until the next refresh). */
data class LocalType(val type: WoTemplate, val baseRev: Int, val synced: Boolean = false, val cid: String? = null)

/** Edits made on the phone laid over the cached server list (offline editing of the plan). */
object TypeOverlay {
    /** Server list with the phone's edits on top; types made offline (negative ids) are appended. A synced entry the server has caught up with is dropped. */
    fun merge(server: List<WoTemplate>, overlay: Map<Int, LocalType>): List<WoTemplate> {
        val ids = server.map { it.id }.toSet()
        val merged = server.map { s ->
            val o = overlay[s.id]
            if (o == null || (o.synced && s.rev >= o.type.rev)) s else o.type.copy(previous = s.previous, lastDone = s.lastDone)
        }
        return merged + overlay.values.filter { it.type.id !in ids }.map { it.type }
    }

    fun typeJson(t: WoTemplate): JSONObject = JSONObject().apply {
        put("id", t.id); put("name", t.name); put("note", t.note); put("rev", t.rev); put("archived", t.archived)
        t.lastDone?.let { put("last_done", it) }
        put("exercises", JSONArray(t.exercisesEn)); put("exercises_de", JSONArray(t.exercisesDe))
        put("items", PlanLogic.itemsJson(t.plan))
    }

    fun toJson(overlay: Map<Int, LocalType>): JSONObject = JSONObject().put(
        "types",
        JSONArray(overlay.values.map { JSONObject().put("base_rev", it.baseRev).put("synced", it.synced).put("cid", it.cid ?: JSONObject.NULL).put("doc", typeJson(it.type)) }),
    )

    fun fromJson(o: JSONObject?): Map<Int, LocalType> {
        val a = o?.optJSONArray("types") ?: return emptyMap()
        return (0 until a.length()).mapNotNull { a.optJSONObject(it) }.mapNotNull { e ->
            val t = e.optJSONObject("doc")?.let(WorkoutParse::template) ?: return@mapNotNull null
            LocalType(t, e.optInt("base_rev"), e.optBoolean("synced"), if (e.isNull("cid")) null else e.optString("cid"))
        }.associateBy { it.type.id }
    }

    /** Body of a queued edit of a type (the full edited doc, based on [LocalType.baseRev]); `id` is for the sender, who sends the rest as the PUT body. */
    fun putOp(o: LocalType): JSONObject = PlanLogic.putBody(o.baseRev, o.type.name, o.type.note, o.type.plan, o.type.archived).put("id", o.type.id)

    /** Body of a queued create for a type made offline (deduped by its client id). */
    fun createOp(o: LocalType): JSONObject = JSONObject().put("client_id", o.cid).put("name", o.type.name).put("note", o.type.note).put("items", PlanLogic.itemsJson(o.type.plan))
}

/** Pure helpers of the Today tab: which type to suggest, how long ago a type was done. */
object TrainingHomeLogic {
    /** Days between [lastDone] (local ISO) and [today]; null when never done or unreadable. */
    fun daysSince(lastDone: String?, today: java.time.LocalDate): Int? {
        val d = runCatching { java.time.LocalDate.parse(lastDone?.take(10) ?: return null) }.getOrNull() ?: return null
        return java.time.temporal.ChronoUnit.DAYS.between(d, today).toInt().coerceAtLeast(0)
    }

    /** No rotation: suggest the type done longest ago (never done first, then list order). */
    fun suggest(types: List<WoTemplate>): WoTemplate? =
        types.filter { !it.archived }.withIndex().minWithOrNull(compareBy({ it.value.lastDone?.take(19) ?: "" }, { it.index }))?.value

    /** The type trained most recently (for "repeat last"); null when none was done. */
    fun lastTrained(types: List<WoTemplate>): WoTemplate? = types.filter { it.lastDone != null }.maxByOrNull { it.lastDone!!.take(19) }
}

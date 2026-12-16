package io.github.jarvis.companion

import io.github.jarvis.companion.data.Draft
import io.github.jarvis.companion.data.LocalSet
import io.github.jarvis.companion.data.LocalWorkout
import io.github.jarvis.companion.data.PlanItem
import io.github.jarvis.companion.data.PlanLogic
import io.github.jarvis.companion.data.PlanParse
import io.github.jarvis.companion.data.PlanRule
import io.github.jarvis.companion.data.PlanSet
import io.github.jarvis.companion.data.RunLogic
import io.github.jarvis.companion.data.TrainingHomeLogic
import io.github.jarvis.companion.data.WoSet
import io.github.jarvis.companion.data.WoTemplate
import io.github.jarvis.companion.data.WorkoutOffline
import io.github.jarvis.companion.data.WorkoutParse
import io.github.jarvis.companion.ui.Sections
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class TrainingTest {
    private fun type(id: Int, name: String, lastDone: String?, archived: Boolean = false) =
        WoTemplate(id, name, emptyList(), emptyList(), emptyList(), lastDone = lastDone, archived = archived)

    private fun wset(id: Int, kg: Double?, reps: Int?, warmup: Boolean = false) =
        WoSet(id, 1, 7, kg, reps, null, null, warmup, "2026-12-07T18:00:00")

    // -- S4: section + Today ----------------------------------------------------------------------
    @Test
    fun trainingIsASectionAvailableWithTheWorkoutsFeature() {
        assertNotNull(Sections.byId(Sections.TRAINING))
        assertTrue(Sections.available(Sections.TRAINING, mapOf("workouts" to true), false))
        assertFalse(Sections.available(Sections.TRAINING, mapOf("workouts" to false), false))
        assertTrue(Sections.available(Sections.TRAINING, null, false)) // status unknown yet: the bar must not jump
        assertNotNull(Sections.titleRes(Sections.TRAINING))
        assertNotNull(Sections.detailRes(Sections.TRAINING))
        assertEquals(listOf(Sections.TRAINING), Sections.decode(Sections.TRAINING))
    }

    @Test
    fun suggestsTheTypeDoneLongestAgoAndNeverDoneFirst() {
        val a = type(1, "A", "2026-12-10T18:00:00")
        val b = type(2, "B", "2026-12-01T18:00:00")
        val c = type(3, "C", null)
        assertEquals(2, TrainingHomeLogic.suggest(listOf(a, b))?.id)
        assertEquals(3, TrainingHomeLogic.suggest(listOf(a, b, c))?.id)
        assertEquals(1, TrainingHomeLogic.suggest(listOf(type(1, "A", null), type(2, "B", null)))?.id) // list order on a tie
        assertNull(TrainingHomeLogic.suggest(emptyList()))
        assertEquals(2, TrainingHomeLogic.suggest(listOf(type(1, "A", null, archived = true), b))?.id)
    }

    @Test
    fun repeatLastIsTheMostRecentlyTrainedType() {
        val a = type(1, "A", "2026-12-10T18:00:00")
        val b = type(2, "B", "2026-12-11T09:00:00")
        assertEquals(2, TrainingHomeLogic.lastTrained(listOf(a, b))?.id)
        assertNull(TrainingHomeLogic.lastTrained(listOf(type(1, "A", null))))
    }

    @Test
    fun daysSinceCountsCalendarDays() {
        val today = LocalDate.parse("2026-12-16")
        assertEquals(0, TrainingHomeLogic.daysSince("2026-12-16T07:00:00", today))
        assertEquals(3, TrainingHomeLogic.daysSince("2026-12-13T21:00:00", today))
        assertNull(TrainingHomeLogic.daysSince(null, today))
        assertNull(TrainingHomeLogic.daysSince("garbage", today))
    }

    // -- parsing of the v2 payloads ---------------------------------------------------------------
    private val typeJson = """
        {"id": 4, "name": "Push A", "note": "warm up shoulder", "rev": 3, "archived": false, "last_done": "2026-12-13T18:00:00",
         "exercises": ["Bench"], "exercises_de": ["Bankdruecken"],
         "items": [{"exercise_id": 7, "note": "seat 4", "rest_s": 150, "superset": "a",
                    "rule": {"kind": "linear", "step_kg": 2.5, "deload_after": 3, "deload_pct": 10, "fails": 1},
                    "sets": [{"type": "warmup", "reps": 8, "weight_kg": 30}, {"type": "working", "reps": 8, "weight_kg": 60}, {"type": "working", "reps": 8, "weight_kg": 60}]}],
         "previous": {"7": [{"id": 1, "workout_id": 2, "exercise_id": 7, "weight_kg": 57.5, "reps": 8, "warmup": false, "done_at": "2026-12-13T18:10:00"}]}}
    """

    @Test
    fun parsesAWorkoutTypeV2() {
        val t = WorkoutParse.template(JSONObject(typeJson))
        assertEquals(3, t.rev)
        assertEquals("warm up shoulder", t.note)
        assertEquals("2026-12-13T18:00:00", t.lastDone)
        val item = t.plan.single()
        assertEquals(150, item.restS)
        assertEquals("a", item.superset)
        assertEquals("linear", item.rule.kind)
        assertEquals(1, item.rule.fails)
        assertEquals(listOf("warmup", "working", "working"), item.sets.map { it.type })
        assertEquals(57.5, t.previous[7]!!.single().weightKg!!, 0.0)
        assertEquals(3, t.items.single().second.size) // the old view of the same plan still works
    }

    @Test
    fun aVersionOneTypeReadsWithDefaults() {
        val t = WorkoutParse.template(JSONObject("""{"id": 1, "name": "Old", "items": [{"exercise_id": 7, "sets": [{"weight_kg": 50, "reps": 5}]}]}"""))
        val item = t.plan.single()
        assertEquals("none", item.rule.kind)
        assertNull(item.superset)
        assertEquals("working", item.sets.single().type)
        assertEquals(0, t.rev)
        assertNull(t.lastDone)
    }

    @Test
    fun parsesProposalsOfAFinishedWorkout() {
        val o = JSONObject(
            """{"id": 9, "started_at": "2026-12-16T18:00:00", "template_id": 4, "template_rev": 3, "exercises": [],
                "proposals": [{"exercise_id": 7, "name": "Bench", "name_de": "Bankdruecken", "rule": "linear", "action": "increase", "reason": "all done", "fails": 0,
                  "current": [{"type": "working", "reps": 8, "weight_kg": 60}], "next": [{"type": "working", "reps": 8, "weight_kg": 62.5}], "applied": false},
                 {"exercise_id": 8, "name": "Squat", "name_de": "Kniebeuge", "rule": "linear", "action": "miss", "reason": "2/3", "fails": 1,
                  "current": [], "next": [], "applied": true}]}""",
        )
        val s = WorkoutParse.summary(o)
        assertEquals(3, s.templateRev)
        assertEquals(2, s.proposals.size)
        assertEquals(62.5, s.proposals[0].next.single().weightKg!!, 0.0)
        assertEquals("Bankdruecken", s.proposals[0].name(true))
        assertEquals(setOf(7), PlanLogic.initialSelection(s.proposals)) // the applied one is not pre-ticked
        assertEquals(setOf(7, 8), PlanLogic.toggle(setOf(7), 8))
        assertEquals(setOf(8), PlanLogic.toggle(setOf(7, 8), 7))
        assertEquals(listOf(7, 8), (0 until PlanLogic.applyBody(listOf(7, 8)).getJSONArray("exercise_ids").length()).map { PlanLogic.applyBody(listOf(7, 8)).getJSONArray("exercise_ids").getInt(it) })
    }

    // -- S5: plan editing --------------------------------------------------------------------------
    @Test
    fun shortFormOfPlannedSets() {
        val warm = PlanSet("warmup", 8, 30.0)
        val w = { reps: Int, kg: Double -> PlanSet("working", reps, kg) }
        assertEquals("3 × 8 · 60 kg", PlanLogic.shortSets(List(3) { w(8, 60.0) }, "kg", "Aufw."))
        assertEquals("1 Aufw. + 3 × 8 · 60 kg", PlanLogic.shortSets(listOf(warm) + List(3) { w(8, 60.0) }, "kg", "Aufw."))
        assertEquals("12 · 10 · 8 · 25/30/35 kg", PlanLogic.shortSets(listOf(w(12, 25.0), w(10, 30.0), w(8, 35.0)), "kg", "Aufw."))
        assertEquals("3 × 10 · BW", PlanLogic.shortSets(List(3) { PlanSet("working", 10, null) }, "kg", "Aufw.", "BW"))
        assertEquals("", PlanLogic.shortSets(emptyList(), "kg", "Aufw."))
    }

    @Test
    fun allWorkingSetsEqualSwitch() {
        val pyramid = listOf(PlanSet("working", 12, 25.0), PlanSet("working", 10, 30.0))
        assertFalse(PlanLogic.uniform(pyramid))
        val flat = PlanLogic.uniformSets(listOf(PlanSet("warmup", 8, 20.0)) + pyramid, 3, 8, 60.0)
        assertTrue(PlanLogic.uniform(flat))
        assertEquals(listOf("warmup", "working", "working", "working"), flat.map { it.type }) // warm-ups stay
        val edited = PlanLogic.applyToWorking(flat, reps = 6, kg = 65.0)
        assertEquals(listOf(8, 6, 6, 6), edited.map { it.reps }) // one row edits every working set, not the warm-up
        assertEquals(listOf(20.0, 65.0, 65.0, 65.0), edited.map { it.weightKg })
        assertEquals(5, PlanLogic.pattern(flat, 5, 5).count { it.type == "working" })
        assertEquals(2, PlanLogic.addWarmup(flat).count { it.type == "warmup" })
        assertEquals(4, PlanLogic.working(PlanLogic.addWorking(flat)).size)
    }

    @Test
    fun reorderAndSuperset() {
        assertEquals(listOf("b", "a", "c"), PlanLogic.move(listOf("a", "b", "c"), 1, 0))
        assertEquals(listOf("a", "b", "c"), PlanLogic.move(listOf("a", "b", "c"), 5, 0))
        val items = listOf(PlanItem(1), PlanItem(2), PlanItem(3))
        val paired = PlanLogic.toggleSuperset(items, 0)
        assertEquals(listOf("a", "a", null), paired.map { it.superset })
        assertEquals(listOf(null, "a", null), PlanLogic.toggleSuperset(paired, 0).map { it.superset })
        assertEquals("b", PlanLogic.newSupersetId(paired))
    }

    @Test
    fun putBodyCarriesTheRevisionAndTheItems() {
        val body = PlanLogic.putBody(
            3, name = "Push A", items = listOf(PlanItem(7, listOf(PlanSet("working", 8, 60.0)), PlanRule("double", 2.5, 8, 12), 120, "seat", "a")),
        )
        assertEquals(3, body.getInt("rev"))
        val item = body.getJSONArray("items").getJSONObject(0)
        assertEquals("double", item.getJSONObject("rule").getString("kind"))
        assertEquals(12, item.getJSONObject("rule").getInt("rep_max"))
        assertEquals("a", item.getString("superset"))
        assertEquals(60.0, item.getJSONArray("sets").getJSONObject(0).getDouble("weight_kg"), 0.0)
        assertFalse(body.has("archived"))
        // what we write we can read back
        val back = PlanParse.item(item)
        assertEquals(PlanRule("double", 2.5, 8, 12, 3, 10, 0), back.rule)
    }

    @Test
    fun staleRevisionAnswerYieldsTheCurrentType() {
        val msg = JSONObject().put("error", "stale").put("template", JSONObject(typeJson)).toString()
        assertEquals(3, PlanLogic.staleTemplate(msg)!!.getInt("rev"))
        assertNull(PlanLogic.staleTemplate("HTTP 409"))
        assertNull(PlanLogic.staleTemplate(JSONObject().put("error", "other").toString()))
        assertNull(PlanLogic.staleTemplate(null))
    }

    // -- S6: plan to log ---------------------------------------------------------------------------
    private val benchPlan = PlanItem(
        7, listOf(PlanSet("warmup", 8, 30.0), PlanSet("working", 8, 60.0), PlanSet("working", 8, 60.0)), PlanRule("linear"), restS = 90, superset = "a",
    )

    @Test
    fun rowsFollowThePlanAndAlignPreviousByKind() {
        val prev = listOf(wset(1, 30.0, 8, warmup = true), wset(2, 57.5, 8), wset(3, 57.5, 7))
        val rows = RunLogic.rows(benchPlan, emptyList(), prev)
        assertEquals(listOf("warmup", "working", "working"), rows.map { it.type })
        assertEquals(30.0, rows[0].previous!!.weightKg!!, 0.0)
        assertEquals(57.5, rows[1].previous!!.weightKg!!, 0.0)
        assertEquals(7, rows[2].previous!!.reps)
        assertEquals(60.0, rows[2].target!!.weightKg!!, 0.0)
        assertTrue(rows.all { it.done == null })
    }

    @Test
    fun rowsAreDoneInOrderAndExtraRowsAppend() {
        val rows = RunLogic.rows(benchPlan, listOf(wset(10, 30.0, 8, warmup = true)), emptyList(), extra = 1)
        assertEquals(4, rows.size)
        assertEquals(10, rows[0].done!!.id)
        assertNull(rows[1].done)
        assertNull(rows[3].target) // an added set has no target
        assertEquals(1 to 4, RunLogic.progress(listOf(rows)).let { it.first to it.second })
    }

    @Test
    fun withoutAPlanTheLastSessionOfTheSameTypeIsTheTarget() {
        val rows = RunLogic.rows(null, emptyList(), listOf(wset(1, 50.0, 10), wset(2, 50.0, 9)))
        assertEquals(2, rows.size)
        assertEquals(10, rows[0].target!!.reps)
        assertEquals(9, rows[1].previous!!.reps)
    }

    @Test
    fun tickLogsTheTargetPrefilledWithPlanAttached() {
        val rows = RunLogic.rows(benchPlan, emptyList(), listOf(wset(1, 30.0, 8, warmup = true)))
        val d = RunLogic.tickDraft(rows[1], null)
        assertEquals(60.0, d.weightKg!!, 0.0)
        assertEquals(8, d.reps)
        val s = RunLogic.tickSet("c1", -5, 7, rows[1], d, benchPlan, "2026-12-16T18:00:00")
        assertFalse(s.warmup)
        assertEquals(8, s.targetReps)
        assertEquals(60.0, s.targetWeight!!, 0.0)
        assertEquals("a", s.superset)
        assertTrue(RunLogic.tickSet("c2", -6, 7, rows[0], RunLogic.tickDraft(rows[0], null), benchPlan, "x").warmup)
    }

    @Test
    fun tickFallsBackToPreviousThenCarryAndKeepsCardioNumbers() {
        val treadmill = PlanItem(9, listOf(PlanSet("working", null, null, 600)))
        val prev = listOf(WoSet(1, 1, 9, null, null, 600, null, false, "x", speedKmh = 11.0, inclinePct = 5.0, level = 2.0))
        val d = RunLogic.tickDraft(RunLogic.rows(treadmill, emptyList(), prev)[0], null)
        assertEquals(600, d.seconds)
        assertEquals(11.0, d.speedKmh!!, 0.0) // the plan has no cardio numbers: last time's carry over
        assertEquals(5.0, d.inclinePct!!, 0.0)
        val carry = Draft(40.0, 6)
        val row = RunLogic.rows(PlanItem(3), emptyList(), emptyList(), extra = 1)[0]
        assertEquals(40.0, RunLogic.tickDraft(row, carry).weightKg!!, 0.0)
    }

    @Test
    fun restUsesTheExercisesOwnTimeAndSkipsBeforeADropSet() {
        assertEquals(90, RunLogic.restAfter(benchPlan, "working", 120))
        assertEquals(120, RunLogic.restAfter(PlanItem(1), "working", 120))
        assertEquals(0, RunLogic.restAfter(benchPlan, "drop", 120))
    }

    @Test
    fun supersetNeighboursAreOneGroup() {
        val items = mapOf(1 to PlanItem(1, superset = "a"), 2 to PlanItem(2, superset = "a"), 3 to PlanItem(3), 4 to PlanItem(4, superset = "b"))
        assertEquals(listOf(listOf(1, 2), listOf(3), listOf(4)), RunLogic.groups(listOf(1, 2, 3, 4), items))
    }

    // -- offline: set rows carry cardio fields and plan targets -------------------------------------
    @Test
    fun queuedSetsCarryCardioFieldsAndTargets() {
        val s = LocalSet(
            "c1", -2, 9, null, null, 600, null, false, "2026-12-16T18:00:00",
            speedKmh = 11.5, inclinePct = 4.0, level = 3.0, targetReps = 8, targetWeight = 60.0, superset = "a",
        )
        val w = LocalWorkout("w1", -1, "2026-12-16T17:50:00", templateId = 4, sets = listOf(s))
        val body = WorkoutOffline.syncBody(w)
        val row = body.getJSONArray("sets").getJSONObject(0)
        assertEquals("c1", row.getString("client_id")) // dedupe key
        assertEquals(11.5, row.getDouble("speed_kmh"), 0.0)
        assertEquals(4.0, row.getDouble("incline_pct"), 0.0)
        assertEquals(3.0, row.getDouble("level"), 0.0)
        assertEquals(8, row.getInt("target_reps"))
        assertEquals(60.0, row.getDouble("target_weight"), 0.0)
        assertEquals("a", row.getString("superset"))
        // and a stored workout survives the phone's JSON file with them
        val back = WorkoutOffline.fromJson(WorkoutOffline.toJson(w)).sets.single()
        assertEquals(11.5, back.speedKmh!!, 0.0)
        assertEquals(8, back.targetReps)
        assertEquals("a", back.superset)
    }

    // -- outbox ops for the plan ---------------------------------------------------------------------
    private val server = WorkoutParse.template(JSONObject(typeJson)) // rev 3

    @Test
    fun anOfflineEditSitsOnTopOfTheCachedTypeAndKeepsItsBaseRevision() {
        val edited = server.copy(name = "Push B", plan = server.plan.map { it.copy(restS = 60) })
        val lt = io.github.jarvis.companion.data.LocalType(edited, baseRev = 3)
        val merged = io.github.jarvis.companion.data.TypeOverlay.merge(listOf(server), mapOf(server.id to lt))
        assertEquals("Push B", merged.single().name)
        assertEquals(server.lastDone, merged.single().lastDone) // server-owned fields stay
        assertEquals(server.previous, merged.single().previous)
        val op = io.github.jarvis.companion.data.TypeOverlay.putOp(lt)
        assertEquals(4, op.getInt("id"))
        assertEquals(3, op.getInt("rev")) // based on the revision we last saw, however many edits followed
        assertEquals(60, op.getJSONArray("items").getJSONObject(0).getInt("rest_s"))
    }

    @Test
    fun aConfirmedEditIsDroppedOnceTheServerListCaughtUp() {
        val confirmed = io.github.jarvis.companion.data.LocalType(server.copy(rev = 4, name = "Push B"), 3, synced = true)
        assertEquals("Push B", io.github.jarvis.companion.data.TypeOverlay.merge(listOf(server), mapOf(4 to confirmed)).single().name)
        val fresh = server.copy(rev = 4, name = "Push C") // someone edited again: the server's list wins over a synced entry
        assertEquals("Push C", io.github.jarvis.companion.data.TypeOverlay.merge(listOf(fresh), mapOf(4 to confirmed)).single().name)
    }

    @Test
    fun aTypeMadeOfflineIsListedAndQueuedWithItsClientId() {
        val made = io.github.jarvis.companion.data.LocalType(WoTemplate(-3, "Legs", emptyList(), emptyList(), emptyList(), plan = listOf(benchPlan)), 0, cid = "cid-1")
        val merged = io.github.jarvis.companion.data.TypeOverlay.merge(listOf(server), mapOf(-3 to made))
        assertEquals(listOf(4, -3), merged.map { it.id })
        val body = io.github.jarvis.companion.data.TypeOverlay.createOp(made)
        assertEquals("cid-1", body.getString("client_id"))
        assertEquals("Legs", body.getString("name"))
        assertEquals(1, body.getJSONArray("items").length())
    }

    @Test
    fun theOverlaySurvivesTheCacheFile() {
        val m = mapOf(4 to io.github.jarvis.companion.data.LocalType(server, 3), -3 to io.github.jarvis.companion.data.LocalType(WoTemplate(-3, "Legs", emptyList(), emptyList(), emptyList()), 0, cid = "c"))
        val back = io.github.jarvis.companion.data.TypeOverlay.fromJson(io.github.jarvis.companion.data.TypeOverlay.toJson(m))
        assertEquals(setOf(4, -3), back.keys)
        assertEquals(server.plan, back[4]!!.type.plan)
        assertEquals("c", back[-3]!!.cid)
        assertEquals(3, back[4]!!.baseRev)
    }

    @Test
    fun applyingProposalsWritesTheNextRowsAndFailsIntoThePlanLocally() {
        val s = WorkoutParse.summary(
            JSONObject(
                """{"id": 9, "template_id": 4, "exercises": [], "proposals": [{"exercise_id": 7, "name": "Bench", "rule": "linear", "action": "increase", "fails": 2,
                   "current": [{"type": "working", "reps": 8, "weight_kg": 60}], "next": [{"type": "working", "reps": 8, "weight_kg": 62.5}], "applied": false}]}""",
            ),
        )
        val items = PlanLogic.applyLocal(server.plan, s.proposals, setOf(7))
        assertEquals(listOf(62.5), items.single().sets.map { it.weightKg })
        assertEquals(2, items.single().rule.fails)
        assertEquals(server.plan, PlanLogic.applyLocal(server.plan, s.proposals, emptySet())) // skipping leaves the plan unchanged
    }

    @Test
    fun theLocalWorkoutKeepsItsPlanAndRevisionOnDisk() {
        val w = LocalWorkout("w1", -1, "2026-12-16T17:50:00", templateId = 4, templateRev = 3, plan = mapOf(7 to benchPlan), notes = mapOf(7 to "seat 4"))
        val back = WorkoutOffline.fromJson(WorkoutOffline.toJson(w))
        assertEquals(3, back.templateRev)
        assertEquals(benchPlan, back.plan[7])
        assertEquals("seat 4", back.notes[7])
    }
}

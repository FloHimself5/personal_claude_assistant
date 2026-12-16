package io.github.jarvis.companion

import io.github.jarvis.companion.data.ChartMetric
import io.github.jarvis.companion.data.Draft
import io.github.jarvis.companion.data.WoPoint
import io.github.jarvis.companion.data.WoSet
import io.github.jarvis.companion.data.WoWeek
import io.github.jarvis.companion.data.WorkoutLogic
import io.github.jarvis.companion.data.WorkoutParse
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WorkoutsTest {
    private fun set(id: Int, kg: Double?, reps: Int?, warmup: Boolean = false, pr: List<String> = emptyList()) =
        WoSet(id, 1, 7, kg, reps, null, null, warmup, "2026-12-07T18:00:00", pr)

    private fun point(date: String, top: Double?, e1: Double?, vol: Double, reps: Int?, pr: Boolean = false) =
        WoPoint(1, date, top, e1, vol, reps, null, 3, pr)

    @Test
    fun ghostRowsComeFromLastTimeAndSkipWarmups() {
        val last = listOf(set(1, 40.0, 5, warmup = true), set(2, 60.0, 8), set(3, 60.0, 8), set(4, 60.0, 7))
        val lines = WorkoutLogic.lines(listOf(set(9, 62.5, 8)), last)
        assertEquals(3, lines.size)
        assertEquals(62.5, lines[0].done!!.weightKg!!, 0.0)
        assertNull(lines[0].ghost)
        assertEquals(Draft(60.0, 8), lines[1].ghost)
        assertEquals(Draft(60.0, 7), lines[2].ghost)
        assertEquals(Draft(62.5, 8), WorkoutLogic.nextDraft(listOf(set(9, 62.5, 8)), last)) // today's change carries on
        assertEquals(Draft(60.0, 8), WorkoutLogic.nextDraft(listOf(set(8, 40.0, 5, warmup = true)), last))
    }

    @Test
    fun templatePlanWinsAndAfterThePlanTheLastDoneSetRepeats() {
        val plan = listOf(Draft(80.0, 5), Draft(80.0, 5))
        assertEquals(Draft(80.0, 5), WorkoutLogic.nextDraft(emptyList(), emptyList(), plan))
        val done = listOf(set(1, 80.0, 5), set(2, 82.5, 5))
        assertEquals(Draft(82.5, 5), WorkoutLogic.nextDraft(done, emptyList(), plan))
        assertEquals(Draft(), WorkoutLogic.nextDraft(emptyList(), emptyList()))
    }

    @Test
    fun steppersSnapToTheUnitGrid() {
        assertEquals(62.5, WorkoutLogic.stepWeight(60.0, "kg", 1), 1e-9)
        assertEquals(57.5, WorkoutLogic.stepWeight(60.0, "kg", -1), 1e-9)
        assertEquals(62.5, WorkoutLogic.stepWeight(61.0, "kg", 1), 1e-9)
        assertEquals(60.0, WorkoutLogic.stepWeight(61.0, "kg", -1), 1e-9)
        assertEquals(0.0, WorkoutLogic.stepWeight(1.0, "kg", -1), 1e-9)
        assertEquals(2.5, WorkoutLogic.stepWeight(null, "kg", 1), 1e-9)
        val lb135 = 135 * WorkoutLogic.LB
        assertEquals("140 lb", WorkoutLogic.fmtWeight(WorkoutLogic.stepWeight(lb135, "lb", 1), "lb"))
        assertEquals(9, WorkoutLogic.stepReps(8, 1))
        assertEquals(0, WorkoutLogic.stepReps(0, -1))
        assertEquals(75, WorkoutLogic.stepSeconds(60, 1))
    }

    @Test
    fun cardioNumbersShowAndOlderServersStillParse() {
        val s = WorkoutParse.set(JSONObject("""{"id":1,"workout_id":1,"exercise_id":2,"seconds":1800,"speed_kmh":11.0,"incline_pct":5.0,"level":null,"warmup":false,"done_at":"2026-12-07T18:00:00"}"""))
        assertEquals(" · 11 km/h · 5 % incline", WorkoutLogic.cardioText(WorkoutLogic.draftOf(s)))
        assertEquals("30:00 · 11 km/h · 5 % incline".replace("30:00", WorkoutLogic.clock(1800)), WorkoutLogic.rowText(WorkoutLogic.draftOf(s), "kg"))
        assertEquals(5.0, WorkoutLogic.setBody(2, WorkoutLogic.draftOf(s), "c1").getDouble("incline_pct"), 0.0)
        val old = WorkoutParse.set(JSONObject("""{"id":2,"workout_id":1,"exercise_id":2,"reps":8,"weight_kg":60.0,"warmup":false,"done_at":"2026-12-07T18:00:00"}"""))
        assertEquals("", WorkoutLogic.cardioText(WorkoutLogic.draftOf(old)))
    }

    @Test
    fun formatting() {
        assertEquals("62.5 kg", WorkoutLogic.fmtWeight(62.5, "kg"))
        assertEquals("135 lb", WorkoutLogic.fmtWeight(61.23, "lb"))
        assertEquals("60 × 8", WorkoutLogic.rowText(Draft(60.0, 8), "kg"))
        assertEquals("× 10", WorkoutLogic.rowText(Draft(reps = 10), "kg"))
        assertEquals("1:00", WorkoutLogic.rowText(Draft(seconds = 60), "kg"))
        assertEquals("9.8 t", WorkoutLogic.fmtVolume(9800.0, "kg"))
        assertEquals("640 kg", WorkoutLogic.fmtVolume(640.0, "kg"))
        assertEquals("1:45", WorkoutLogic.clock(105))
        assertEquals(2, WorkoutLogic.restLeft(10_000, 8_500))
        assertEquals(0, WorkoutLogic.restLeft(null, 0))
        assertTrue(WorkoutLogic.canTick(Draft(60.0, 8)))
        assertFalse(WorkoutLogic.canTick(Draft(60.0, 0)))
    }

    @Test
    fun chartDataByDateWithPrFlags() {
        val pts = listOf(
            point("2026-11-02", 80.0, 93.3, 2000.0, 5),
            point("2026-11-09", null, null, 0.0, 10), // bodyweight-only day: no weight point
            point("2026-11-30", 85.0, 99.2, 2125.0, 5, pr = true),
        )
        val d = WorkoutLogic.chart(pts, ChartMetric.WEIGHT, "kg")
        assertEquals(2, d.xs.size)
        assertEquals(listOf(0f, 1f), d.xs)
        assertEquals(listOf(false, true), d.pr)
        assertTrue(d.ys[0] < d.ys[1] && d.ys.all { it in 0f..1f })
        assertTrue(d.min < 80 && d.max > 85)
        assertEquals("2026-11-02", d.first)
        assertEquals(3, WorkoutLogic.chart(pts, ChartMetric.REPS, "kg").xs.size)
        assertTrue(WorkoutLogic.chart(emptyList(), ChartMetric.E1RM, "kg").empty)
        assertEquals(listOf(0.5f), WorkoutLogic.chart(pts.take(1), ChartMetric.E1RM, "kg").xs)
    }

    @Test
    fun weekBarsScalePerSeries() {
        val (bars, line) = WorkoutLogic.weekBars(listOf(WoWeek("a", 1, 10, 500.0), WoWeek("b", 3, 30, 2000.0), WoWeek("c", 0, 0, 0.0)))
        assertEquals(listOf(1f / 3, 1f, 0f), bars)
        assertEquals(listOf(0.25f, 1f, 0f), line)
    }

    @Test
    fun healthConnectPlanHasOrderedSegmentsWithRepsAndNoWeights() {
        fun s(id: Int, at: String, reps: Int, warm: Boolean = false) = WoSet(id, 3, 7, 60.0, reps, null, null, warm, at)
        val w = io.github.jarvis.companion.data.WoSummary(
            3, "2026-12-07T18:00:00", "2026-12-07T18:50:00", "Push", 50, 5, 0.0, 0,
            listOf(
                io.github.jarvis.companion.data.WoBlock(8, "Dips", "Dips", "bodyweight", listOf(s(4, "2026-12-07T18:30:00", 10)), key = "dips"),
                io.github.jarvis.companion.data.WoBlock(7, "Bench press", "Bankdrücken", "weight",
                    listOf(s(1, "2026-12-07T18:05:00", 5, warm = true), s(2, "2026-12-07T18:10:00", 8), s(3, "2026-12-07T18:30:30", 8)), key = "bench_press"),
            ),
        )
        val zone = java.time.ZoneOffset.UTC
        val p = io.github.jarvis.companion.health.WorkoutHc.plan(w, zone)!!
        assertEquals("jarvis-workout-3", p.clientId)
        assertTrue(io.github.jarvis.companion.health.WorkoutHc.ownRecord(p.clientId))
        assertFalse(io.github.jarvis.companion.health.WorkoutHc.ownRecord("other-app-1"))
        assertEquals(2, p.segments.size)
        val (bench, dips) = p.segments
        assertEquals(androidx.health.connect.client.records.ExerciseSegment.EXERCISE_SEGMENT_TYPE_BENCH_PRESS, bench.type)
        assertEquals(16, bench.reps) // warm-up left out
        assertEquals(androidx.health.connect.client.records.ExerciseSegment.EXERCISE_SEGMENT_TYPE_OTHER_WORKOUT, dips.type)
        assertTrue(!dips.start.isBefore(bench.end)) // no overlap although dips started before bench's last set
        assertTrue(!p.end.isBefore(dips.end) && !bench.start.isBefore(p.start))
    }

    @Test
    fun setBodyAndParsing() {
        val b = WorkoutLogic.setBody(7, Draft(60.0, 8), "c1")
        assertEquals(7, b.getInt("exercise_id"))
        assertEquals("c1", b.getString("client_id"))
        assertFalse(b.has("seconds"))
        val st = WorkoutParse.state(
            JSONObject(
                """{"unit":"lb","share_partner":true,"rest_seconds":90,"active":{"id":3,"started_at":"2026-12-07T18:00:00","finished_at":null,
                "title":"Push","minutes":20,"sets":2,"volume":960,"prs":1,"exercises":[{"exercise_id":7,"name":"Bench press","name_de":"Bankdrücken",
                "kind":"weight","sets":[{"id":1,"workout_id":3,"exercise_id":7,"weight_kg":60,"reps":8,"seconds":null,"metres":null,"warmup":false,
                "done_at":"2026-12-07T18:05:00","pr":["weight"]}]}]},"week":{"week":"2026-12-07","sessions":1,"sets":2,"volume":960,"prs":["Bench press 60 kg × 8"]},
                "templates":[{"id":1,"name":"Push A","items":[{"exercise_id":7,"sets":[{"weight_kg":60,"reps":8}]}],"exercises":["Bench press"],"exercises_de":["Bankdrücken"]}]}""",
            ),
        )
        assertEquals("lb", st.unit)
        assertEquals(90, st.restSeconds)
        val a = st.active!!
        assertNull(a.finishedAt)
        assertEquals("Bankdrücken", a.blocks[0].name(true))
        assertEquals(listOf("weight"), a.blocks[0].sets[0].pr)
        assertNull(a.blocks[0].sets[0].seconds)
        assertEquals(listOf(7 to listOf(Draft(60.0, 8))), st.templates[0].items)
        assertEquals(1, st.week.sessions)
    }

    @Test
    fun exerciseMuscleEquipmentAndOldServers() {
        val e = WorkoutParse.exercise(JSONObject("""{"id":5,"key":"custom_x","name_en":"Sled","name_de":"Schlitten","kind":"distance","custom":true,"muscle":"legs","equipment":"other"}"""))
        assertEquals("legs", e.muscle)
        assertEquals("other", e.equipment)
        val old = WorkoutParse.exercise(JSONObject("""{"id":6,"key":"k","name_en":"A","name_de":"B","kind":"weight","custom":false}"""))
        assertEquals("", old.muscle)
        assertEquals("", old.equipment)
    }

    @Test fun elapsedClockOfARunningWorkout() {
        val z = java.time.ZoneOffset.UTC
        val start = java.time.LocalDateTime.parse("2026-12-07T18:00:00").toInstant(z).toEpochMilli()
        assertEquals("0:00", WorkoutLogic.elapsed("2026-12-07T18:00:00", start - 5000, z))
        assertEquals("42:10", WorkoutLogic.elapsed("2026-12-07T18:00:00", start + (42 * 60 + 10) * 1000L, z))
        assertEquals("1:05:09", WorkoutLogic.elapsed("2026-12-07T18:00:00.123456", start + (3600 + 5 * 60 + 9) * 1000L, z))
        assertNull(WorkoutLogic.elapsed("garbage", start, z))
    }

    private fun tpl(id: Int, name: String) = io.github.jarvis.companion.data.WoTemplate(id, name, emptyList(), emptyList(), emptyList())
    private fun item(id: Int, title: String, pr: Boolean = false) = io.github.jarvis.companion.data.WoListItem(id, "2026-12-0$id", title, emptyList(), emptyList(), 3, 100.0, 30, pr)

    @Test fun nextTemplateRotatesAfterTheLastTrained() {
        val ts = listOf(tpl(1, "Push"), tpl(2, "Pull"), tpl(3, "Legs"))
        assertEquals("Push", WorkoutLogic.nextTemplate(ts, emptyList())?.name)
        assertEquals("Legs", WorkoutLogic.nextTemplate(ts, listOf(item(2, "pull"), item(1, "Push")))?.name)
        assertEquals("Push", WorkoutLogic.nextTemplate(ts, listOf(item(3, "Legs")))?.name)
        assertNull(WorkoutLogic.nextTemplate(emptyList(), emptyList()))
    }

    @Test fun focusPicksPickedThenFirstUnlogged() {
        assertEquals(2, WorkoutLogic.focusId(listOf(1, 2, 3), 2, setOf(1)))
        assertEquals(2, WorkoutLogic.focusId(listOf(1, 2, 3), 9, setOf(1)))
        assertEquals(3, WorkoutLogic.focusId(listOf(1, 2, 3), null, setOf(1, 2, 3)))
        assertNull(WorkoutLogic.focusId(emptyList(), null, emptySet()))
    }

    @Test fun recordSessionsKeepOnlyPrs() {
        assertEquals(listOf(2), WorkoutLogic.recordSessions(listOf(item(1, "A"), item(2, "B", true))).map { it.id })
    }
}

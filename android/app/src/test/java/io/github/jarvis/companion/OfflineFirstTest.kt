package io.github.jarvis.companion

import io.github.jarvis.companion.data.Draft
import io.github.jarvis.companion.data.ListDetail
import io.github.jarvis.companion.data.ListItem
import io.github.jarvis.companion.data.ListSummary
import io.github.jarvis.companion.data.ListsLogic
import io.github.jarvis.companion.data.LocalSet
import io.github.jarvis.companion.data.LocalWorkout
import io.github.jarvis.companion.data.LocalWorkoutStore
import io.github.jarvis.companion.data.NotesLogic
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.WoRecords
import io.github.jarvis.companion.data.WorkoutOffline
import io.github.jarvis.companion.ui.OfflineController
import io.github.jarvis.companion.ui.TrainingController
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.time.ZoneOffset

/** Offline-first workouts, lists and notes: local session, outbox, client ids, local PRs, cache fallback. */
class OfflineFirstTest {
    private val dir: File = Files.createTempDirectory("offline").toFile()
    private val scope = CoroutineScope(Dispatchers.Unconfined + Job())
    private var clock = 1_765_476_000_000L // 2025-12-11T18:00Z

    @After fun tearDown() {
        scope.cancel()
        dir.deleteRecursively()
    }

    private val pack = """{"unit":"kg","rest_seconds":90,
        "exercises":[{"id":1,"key":"bench_press","name_en":"Bench press","name_de":"Bankdrücken","kind":"weight"}],
        "templates":[{"id":5,"name":"Push","exercises":["Bench press"],"exercises_de":["Bankdrücken"],"items":[{"exercise_id":1,"sets":[{"weight_kg":60,"reps":8}]}]}],
        "last":{"1":[{"id":9,"workout_id":3,"exercise_id":1,"weight_kg":60,"reps":8,"done_at":"2025-12-08T18:00:00"}]},
        "records":{"1":{"weight_kg":60,"e1rm":76,"reps_at":[[60,8]]}}}"""

    private fun outbox() = OfflineController(scope, { null }, OfflineQueue(File(dir, "queue.json")), onChatSent = {}, now = { clock })

    private fun cache() = OfflineCache(File(dir, "cache.json"))

    private fun controller(o: OfflineController = outbox()) = TrainingController(
        scope, { null }, S, now = { clock }, local = LocalWorkoutStore(File(dir, "local.json")), cache = cache(), zone = ZoneOffset.UTC,
    ).also { it.offline = o }

    private fun set(cid: String, kg: Double?, reps: Int?, at: String, warmup: Boolean = false) =
        LocalSet(cid, -1, 1, kg, reps, null, null, warmup, at)

    @Test fun workoutIsLoggedOfflineAndSurvivesAnAppRestart() {
        cache().put(TrainingController.PACK, pack)
        val t = controller()
        t.start(5) // from the cached template, no server
        val ui = t.state.value
        assertNotNull(ui.active)
        assertEquals(listOf(1), ui.order)
        assertEquals(Draft(60.0, 8), t.rowsOf(t.localWorkout()!!, 1).single().target) // the plan comes from the cache
        t.setRowDraft(1, 0, Draft(62.5, 8))
        t.tickRow(1, 0)
        clock += 120_000
        t.addSetRow(1)
        t.tickRow(1, 1)
        assertEquals(2, t.state.value.active!!.sets)
        assertNotNull(t.state.value.restEndMs)
        val first = t.state.value.active!!.blocks.single().sets.first()
        t.editSet(first.id, Draft(65.0, 6))
        t.deleteSet(t.state.value.active!!.blocks.single().sets.last().id)

        // the app is killed and started again: the workout is still there, the outbox still holds it
        val again = controller()
        val w = again.state.value.active
        assertNotNull(w)
        assertEquals("Push", w!!.title)
        assertEquals(listOf(65.0), w.blocks.single().sets.map { it.weightKg })
        assertNotNull(again.state.value.restEndMs)
        val ops = outbox().queued(QueuedOp.WORKOUT)
        assertEquals(1, ops.size) // one entry per workout, the latest snapshot
        val body = JSONObject(ops.single().text)
        assertEquals(1, body.getJSONArray("sets").length())
        assertEquals(1, body.getJSONArray("deleted").length())
        assertEquals(1, again.state.value.pending)

        again.finish()
        assertNull(again.state.value.active)
        assertNotNull(again.state.value.finished)
        assertTrue(JSONObject(outbox().queued(QueuedOp.WORKOUT).single().text).has("finished_at"))
        // history shows the unsynced workout
        assertEquals(w.id, again.state.value.list.first().id)
        again.openWorkout(w.id)
        assertEquals(1, again.state.value.detail!!.sets)
    }

    @Test fun localPrUsesEpleyAndTheServerRecords() {
        assertEquals(80.0, WorkoutOffline.e1rm(60.0, 10)!!, 0.001)
        assertEquals(100.0, WorkoutOffline.e1rm(100.0, 1)!!, 0.001)
        assertNull(WorkoutOffline.e1rm(null, 5))
        val records = mapOf(1 to WoRecords(weight = 60.0, e1rm = 76.0, repsAt = mapOf(60.0 to 8)))
        val w = LocalWorkout(
            "w", -1, "2025-12-11T18:00:00",
            sets = listOf(
                set("a", 65.0, 6, "2025-12-11T18:01:00"), // heavier: weight + e1rm PR
                set("b", 60.0, 10, "2025-12-11T18:02:00"), // more reps at 60: reps + e1rm PR
                set("c", 100.0, 5, "2025-12-11T18:03:00", warmup = true), // warm-ups never count
            ),
        )
        val prs = WorkoutOffline.localPrs(records, listOf(w))
        assertEquals(listOf("weight", "e1rm"), prs["a"])
        assertEquals(listOf("e1rm", "reps"), prs["b"])
        assertNull(prs["c"])
        // no history: the first workout is the baseline, the second can beat it
        val w2 = w.copy(cid = "w2", sets = listOf(set("d", 70.0, 5, "2025-12-12T18:00:00")))
        val fresh = WorkoutOffline.localPrs(emptyMap(), listOf(w, w2))
        assertNull(fresh["a"])
        assertEquals(listOf("weight", "e1rm"), fresh["d"])
        // the server's confirmation replaces the local guess
        val synced = WorkoutOffline.applySync(w, JSONObject("""{"workout":{"id":12},"set_ids":{"a":40},"prs":{}}"""))
        assertEquals(12, synced.serverId)
        assertTrue(synced.sets.first().prConfirmed)
        assertEquals(emptyList<String>(), WorkoutOffline.withLocalPrs(synced, prs).sets.first().pr)
    }

    @Test fun syncBodyIsIdempotentByClientIds() {
        val w = LocalWorkout("w-1", -1, "2025-12-11T18:00:00", sets = listOf(set("s2", 60.0, 8, "18:02"), set("s1", 60.0, 8, "18:01")), deleted = listOf("s0"))
        val a = WorkoutOffline.syncBody(w)
        assertEquals(a.toString(), WorkoutOffline.syncBody(WorkoutOffline.fromJson(WorkoutOffline.toJson(w))).toString())
        assertEquals("w-1", a.getString("client_id"))
        val sets = a.getJSONArray("sets")
        assertEquals(listOf("s1", "s2"), (0 until sets.length()).map { sets.getJSONObject(it).getString("client_id") }) // in order
        assertTrue(OfflineLogic.newId() != OfflineLogic.newId())
    }

    @Test fun outboxKeepsOrderAndReplacesInPlace() {
        val q = OfflineQueue(File(dir, "q.json"))
        q.add(QueuedOp("chat1", QueuedOp.CHAT, "hi", 1))
        q.upsert(QueuedOp("wo:a", QueuedOp.WORKOUT, "v1", 2))
        q.add(QueuedOp("note1", QueuedOp.NOTE, "n", 3))
        q.upsert(QueuedOp("wo:a", QueuedOp.WORKOUT, "v2", 9)) // a newer snapshot keeps the first place
        assertEquals(listOf("chat1", "wo:a", "note1"), OfflineLogic.ordered(q.all()).map { it.id })
        assertEquals("v2", q.get("wo:a")!!.text)
        assertEquals(2L, q.get("wo:a")!!.ts)
        // the flush sent v1 while v2 was written: v2 stays to go again
        assertFalse(q.removeSent(QueuedOp("wo:a", QueuedOp.WORKOUT, "v1", 2)))
        assertTrue(q.removeSent(QueuedOp("wo:a", QueuedOp.WORKOUT, "v2", 2)))
        assertEquals(listOf("chat1", "note1"), OfflineQueue(File(dir, "q.json")).all().map { it.id }) // persisted
        // state uploads never wait for the "send old items?" question
        val old = QueuedOp("wo:b", QueuedOp.WORKOUT, "x", 0)
        assertFalse(OfflineLogic.isOld(old, 10 * OfflineLogic.OLD_MS))
        assertTrue(OfflineLogic.isOld(old.copy(kind = QueuedOp.CHAT), 10 * OfflineLogic.OLD_MS))
    }

    @Test fun outboxChipCountsEveryKind() {
        val o = outbox()
        o.enqueue(QueuedOp.CHAT, "hello")
        o.submit(QueuedOp.WORKOUT, "wo:x", "{}")
        o.submit(QueuedOp.LIST, "list:c1", "{}")
        o.submit(QueuedOp.LIST, "list:c1", "{\"done\":true}")
        assertEquals(3, o.state.value.pending.size)
    }

    @Test fun cacheFallbackForListsAndNotes() {
        val c = cache()
        val d = ListDetail(ListSummary("l1", "Gym", "", false, false, true, "", 1, 0), listOf(ListItem(4, "rope", false, "", "")))
        c.put("lists:l1", ListsLogic.detailJson(d))
        val back = ListsLogic.parseDetail(cache().getJson("lists:l1")!!) // a new process reads the file
        assertEquals(d, back)
        val ops = listOf(
            ListsLogic.opJson("l1", clientId = "c9", text = "chalk", done = false),
            ListsLogic.opJson("l1", itemId = 4, done = true),
            ListsLogic.opJson("l1", clientId = "c9", done = true),
            ListsLogic.opJson("l2", clientId = "zz", text = "other list"),
        )
        val shown = ListsLogic.withPending(back, ops)
        assertEquals(listOf("rope", "chalk"), shown.items.map { it.text })
        assertTrue(shown.items.all { it.done })
        assertEquals("c9", shown.items.last().clientId)
        assertEquals(2, shown.summary.done)
        assertEquals(ListsLogic.opId("l1", "c9"), ListsLogic.opId("l1", "c9")) // one outbox entry per item
        assertFalse(ListsLogic.detailJson(shown).toString().contains("chalk")) // local items are not cached as server ones

        val notes = NotesLogic.pending(listOf("buy chalk" to clock))
        assertEquals("buy chalk", notes.single().text)
        assertTrue(notes.single().id < 0)
        c.put("notes", NotesLogic.listJson(NotesLogic.parseList(org.json.JSONArray("""[{"id":3,"text":"hi","kind":"note","day":"2025-12-10"}]"""))))
        assertEquals("hi", NotesLogic.parseList(cache().getJson("notes")!!.optJSONArray("notes")).single().text)
    }

    @Test fun trainingShowsCachedHistoryWhenOffline() {
        val c = cache()
        c.put(TrainingController.PACK, pack)
        c.put(TrainingController.LIST, """{"workouts":[{"id":3,"started_at":"2025-12-08T18:00:00","title":"Push","sets":3,"volume":1440,"minutes":40,"pr":false}]}""")
        c.put("${TrainingController.HISTORY}1:3m", """{"exercise":{"id":1,"key":"bench_press","name_en":"Bench press","name_de":"Bankdrücken"},"points":[{"workout_id":3,"date":"2025-12-08","top_weight":60,"e1rm":76,"volume":1440,"sets":3}],"sessions":[],"records":{"weight_kg":60}}""")
        val t = controller()
        assertEquals(listOf(3), t.state.value.list.map { it.id })
        assertEquals(1, t.state.value.exercises.size)
        assertEquals(90, t.state.value.restTotal)
        t.start()
        t.addExercise(1)
        t.setRowDraft(1, 0, Draft(70.0, 5))
        t.tickRow(1, 0)
        assertEquals(listOf("weight", "e1rm"), t.state.value.active!!.blocks.single().sets.single().pr) // local badge
        t.openHistory(1)
        assertEquals(2, t.state.value.history!!.points.size) // cached + the unsynced session
    }
}

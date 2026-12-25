package io.github.jarvis.companion

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.BackgroundSends
import io.github.jarvis.companion.data.ListsLogic
import io.github.jarvis.companion.data.MoneyOp
import io.github.jarvis.companion.data.MoneyOutbox
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineLogic.Verdict
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.OutboxOwner
import io.github.jarvis.companion.data.QueueTrouble
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.ShoppingOffline
import io.github.jarvis.companion.data.TodosLogic
import io.github.jarvis.companion.ui.KitchenController
import io.github.jarvis.companion.ui.ListsController
import io.github.jarvis.companion.ui.MoneyController
import io.github.jarvis.companion.ui.NotesController
import io.github.jarvis.companion.ui.OfflineController
import io.github.jarvis.companion.ui.ToolSheetsController
import io.github.jarvis.companion.ui.Undo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** The ways a waiting change could still get lost, arrive twice, late or in the wrong order. */
class NothingLostTest {
    private val dir: File = Files.createTempDirectory("lost").toFile()
    private val scope = CoroutineScope(Dispatchers.Default.limitedParallelism(1) + Job())
    @Volatile private var clock = 1_800_000_000_000
    @Volatile private var url = "http://127.0.0.1:1"
    private val file = File(dir, "queue.json")
    private val queue = OfflineQueue(file)
    private val offline = OfflineController(scope, { Api(url, "t") }, queue, onChatSent = {}, now = { clock })
    private val undos = CopyOnWriteArrayList<Undo>()

    @Before fun setUp() = QueueTrouble.seen()

    @After fun tearDown() {
        QueueTrouble.seen()
        scope.cancel()
        dir.deleteRecursively()
    }

    /** A server that sees method, path and body; [lose] = it does the work but its answer never arrives. */
    private class Server(private val answer: (String, JSONObject) -> Pair<Int, String>) : AutoCloseable {
        private val socket = ServerSocket(0, 20, InetAddress.getLoopbackAddress())
        val url = "http://127.0.0.1:${socket.localPort}"
        val log = CopyOnWriteArrayList<Pair<String, JSONObject>>()
        @Volatile var lose = false
        val writes get() = log.map { it.first }.filter { !it.startsWith("GET") }

        init {
            thread(isDaemon = true) {
                while (!socket.isClosed) {
                    val s = runCatching { socket.accept() }.getOrNull() ?: break
                    runCatching {
                        s.use {
                            val input = it.getInputStream().bufferedReader()
                            val request = input.readLine().split(' ')
                            var length = 0
                            while (true) {
                                val line = input.readLine()
                                if (line.isNullOrEmpty()) break
                                if (line.startsWith("content-length:", ignoreCase = true)) length = line.substringAfter(':').trim().toInt()
                            }
                            val body = CharArray(length).also { b -> var n = 0; while (n < length) n += input.read(b, n, length - n) }.concatToString()
                            val key = request[0] + " " + request[1].removePrefix("/api/v1")
                            val json = if (body.isBlank()) JSONObject() else JSONObject(body)
                            val (code, text) = answer(key, json)
                            log += key to json
                            if (!lose || key.startsWith("GET")) it.getOutputStream().apply {
                                write("HTTP/1.1 $code X\r\nContent-Type: application/json\r\nContent-Length: ${text.toByteArray().size}\r\nConnection: close\r\n\r\n$text".toByteArray())
                                flush()
                            }
                        }
                    }
                }
            }
        }

        override fun close() = socket.close()
    }

    /** The shopping list of a server; [ids] = it names the rows of an add and can cancel one (newer than 0.8.9). */
    private inner class Shop(private val ids: Boolean) {
        val rows = CopyOnWriteArrayList<Pair<Int, String>>()
        private val made = HashMap<String, Int>()
        private var next = 1
        fun put(name: String) = next++.also { rows += it to name }
        private fun list(extra: String = "") = 200 to """{"ok":true$extra,"items":[${rows.joinToString { """{"id":${it.first},"text":"${it.second}"}""" }}]}"""
        val server = Server { r, b ->
            if (r != "POST /kitchen/shopping") return@Server if (r.startsWith("GET /kitchen/shopping")) list() else 200 to """{"items":[],"recipes":[]}"""
            when (b.optString("action")) {
                "add" -> {
                    val id = made.getOrPut(b.getString("client_id")) { put(b.getJSONArray("items").getJSONObject(0).getString("name") + if (ids) " 1 l" else "") } // the product's own name
                    list(if (ids) ""","added":[$id]""" else "")
                }
                "cancel" -> if (!ids) 400 to """{"detail":"action must be add, check, remove or clear"}""" else {
                    made[b.getString("client_id")]?.let { id -> rows.removeIf { it.first == id } }
                    list()
                }
                else -> { rows.removeIf { it.first == b.getInt("id") }; list() }
            }
        }
    }

    private fun collect(f: Flow<Undo>) {
        scope.launch { f.collect { undos += it } }
        Thread.sleep(30)
    }

    private fun later() { clock += OfflineLogic.UNDO_MS + 1; offline.flush() }

    // --- 2: whose changes are they ---

    @Test fun waitingChangesGoOnlyToTheSamePersonOnTheSameServer() {
        val mine = OutboxOwner("https://jarvis.example", "u1")
        assertTrue(mine.matches(OutboxOwner("https://jarvis.example", "u1")))
        assertFalse(mine.matches(OutboxOwner("https://jarvis.example", "u2")))
        assertFalse(mine.matches(OutboxOwner("https://other.example", "u1")))
        assertFalse(OutboxOwner("https://jarvis.example", "").matches(OutboxOwner("https://jarvis.example", ""))) // not known: ask
    }

    // --- 3: damaged file, full storage ---

    @Test fun aDamagedQueueFileIsKeptAndReadEntryByEntry() {
        val whole = """[{"id":"a","kind":"note","text":"one } [ \" two","ts":1},{"id":"b","kind":"note","text":"x","ts":2},{"id":"c","kind":"no"""
        file.writeText(whole) // half a file
        val q = OfflineQueue(file)
        assertEquals(listOf("one } [ \" two", "x"), q.all().map { it.text })
        assertEquals(QueueTrouble.Kind.DAMAGED, QueueTrouble.state.value)
        q.add(QueuedOp("d", QueuedOp.NOTE, "new", 3))
        assertEquals(listOf("a", "b", "d"), OfflineQueue(file).all().map { it.id })
        val aside = dir.listFiles()!!.single { "damaged" in it.name }
        assertEquals(whole, aside.readText())
        q.clear() // another person pairs: nothing of it stays
        assertTrue(dir.listFiles()!!.none { "damaged" in it.name })
        // one odd entry does not take the others with it
        file.writeText("""[{"id":"a"},{"id":"b","kind":"note","text":"x","ts":2}]""")
        assertEquals(listOf("b"), OfflineQueue(file).all().map { it.id })
    }

    @Test fun aDamagedMoneyFileIsReadEntryByEntryToo() {
        val f = File(dir, "money.json")
        MoneyOutbox(f).apply { add(MoneyOp("1", "add", "e1", JSONObject("""{"description":"Bread"}"""), 1)); add(MoneyOp("2", "add", "e2", JSONObject(), 2)) }
        f.writeText(f.readText().dropLast(9))
        val again = MoneyOutbox(f)
        assertEquals(listOf("e1"), again.all().map { it.entryId })
        assertEquals("Bread", again.all().single().body.getString("description"))
        assertEquals(QueueTrouble.Kind.DAMAGED, QueueTrouble.state.value)
        assertEquals(1, dir.listFiles()!!.count { "damaged" in it.name })
    }

    @Test fun aFailedWriteIsReported() {
        val blocked = File(dir, "blocked").also { it.writeText("a file where the folder should be") }
        val q = OfflineQueue(File(blocked, "queue.json"))
        assertFalse(q.upsert(QueuedOp("a", QueuedOp.NOTE, "x", 1)))
        assertEquals(QueueTrouble.Kind.NOT_SAVED, QueueTrouble.state.value)
        assertEquals(1, q.all().size) // still sent if the app stays open
    }

    // --- 4: the tick belongs to the row the add made ---

    private fun addTickLoseTheAnswer(shop: Shop) {
        val k = KitchenController(scope, { Api(url, "t") }, {}, S).also { it.offline = offline }
        k.addShopping("Oat milk", null, null)
        TestServer.until { k.state.value.shopping.isNotEmpty() }
        k.check(k.state.value.shopping.single().id)
        shop.server.lose = true
        url = shop.server.url
        offline.flush()
        TestServer.until { shop.server.writes.isNotEmpty() }
        Thread.sleep(100)
        shop.put("Bread") // the other person, meanwhile
        shop.server.lose = false
        offline.flush()
        TestServer.until { queue.all().isEmpty() }
    }

    @Test fun aLostAnswerNeverTicksTheOtherPersonsItem() {
        val shop = Shop(ids = true)
        addTickLoseTheAnswer(shop)
        assertEquals(listOf("Bread"), shop.rows.map { it.second })
        shop.server.close()
    }

    @Test fun anOlderServerIsNeverAskedToTickByGuess() {
        val shop = Shop(ids = false)
        addTickLoseTheAnswer(shop)
        assertEquals(listOf("Oat milk", "Bread"), shop.rows.map { it.second }) // stays on the list: annoying, not wrong
        shop.server.close()
        val answer = JSONObject("""{"items":[{"id":1,"text":"Milk"},{"id":2,"text":"Bread"}]}""")
        assertEquals(1, ShoppingOffline.rowToTick(answer, " milk ", retry = false))
        assertNull(ShoppingOffline.rowToTick(answer, "milk", retry = true))
        assertNull(ShoppingOffline.rowToTick(answer, "Loaf", retry = false))
        assertEquals(7, ShoppingOffline.rowToTick(answer.put("added", org.json.JSONArray().put(7)), "Loaf", retry = true))
    }

    // --- 5: the newer edit wins ---

    @Test fun anOlderWaitingEditNeverOverwritesANewerOne() {
        val text = HashMap<String, String>()
        val server = Server { r, b ->
            if (b.has("text")) text[r] = b.getString("text")
            if (b.has("due")) text["due"] = b.getString("due")
            if (b.has("when")) text["due"] = b.getString("when")
            200 to """{"items":[{"id":1,"text":"One"}],"list":{"id":"l1","name":"Trip","items":[{"id":7,"text":"Tent"}]}}"""
        }
        val t = ToolSheetsController(scope, { Api(url, "t") }).also { it.offline = offline }
        val l = ListsController(scope, { Api(url, "t") }).also { it.offline = offline }
        val n = NotesController(scope, { Api(url, "t") }).also { it.offline = offline }
        l.open(ListsLogic.parseSummary(JSONObject("""{"id":"l1","name":"Trip"}""")))
        val note = io.github.jarvis.companion.data.Note(3, "old", emptyList(), false, "note", "2026-12-01")
        fun edit(s: String) {
            t.editTodo(1, JSONObject().put("text", "todo $s"))
            l.editItem(7, "item $s")
            n.edit(note, "note $s")
        }
        t.editTodo(1, JSONObject().put("due", "2026-12-01"))
        edit("offline")
        clock += 1
        t.reschedule(1, "2026-12-02")
        clock += 1
        t.editTodo(1, JSONObject().put("due", "2026-12-03"))
        url = server.url // the connection is back, the queue has not noticed yet
        edit("online")
        TestServer.until { queue.all().isEmpty() }
        assertEquals("todo online", text["PATCH /todos/1"])
        assertEquals("item online", text["PATCH /lists/l1/items/7"])
        assertEquals("note online", text["PATCH /notes/3"])
        assertEquals("2026-12-03", text["due"]) // also against another kind of change made in between
        server.close()
    }

    // --- 6 and 9: chat texts are orders, and have a time ---

    @Test fun aLateChatTextWaitsForAYes() {
        val server = Server { _, _ -> 200 to """{"message":{"id":"1","role":"user","text":"x","ts":1}}""" }
        offline.enqueue(QueuedOp.CHAT, "turn on the heater", "c1")
        val written = clock / 1000
        clock += 10 * 60_000
        url = server.url
        offline.flush()
        TestServer.until { offline.state.value.oldAsk == 1 }
        Thread.sleep(50)
        assertTrue(server.log.isEmpty())
        assertTrue(BackgroundSends.due(queue.all(), clock).isEmpty()) // nor does the worker send it
        assertTrue(OfflineLogic.isOld(BackgroundSends.reply("r", "yes", null, 0), OfflineLogic.CHAT_ASK_MS + 1))
        offline.answerOld(true)
        TestServer.until { queue.all().isEmpty() }
        assertEquals(written, server.log.single().second.getLong("at"))
        // that yes was for this one only
        offline.enqueue(QueuedOp.CHAT, "turn it off", "c2")
        clock += OfflineLogic.CHAT_ASK_MS + 1
        offline.flush()
        TestServer.until { offline.state.value.oldAsk == 1 }
        server.close()
    }

    @Test fun onlyTheTomorrowButtonOfANotificationMayWait() {
        assertNull(BackgroundSends.forButton("DONE", "Heater?", 1))
        assertNull(BackgroundSends.forButton(null, "Booked", 1))
        assertEquals(QueuedOp.REMIND, BackgroundSends.forButton("TOMORROW", "Call Mum", 1)!!.kind)
    }

    @Test fun tomorrowCountsFromWhenItWasTyped() = runBlocking<Unit> {
        val server = Server { _, _ -> 200 to """{"items":[],"message":{"id":"1","role":"user","text":"x","ts":1}}""" }
        val t = ToolSheetsController(scope, { Api(url, "t") }).also { it.offline = offline }
        val before = System.currentTimeMillis() / 1000
        t.addTodo("milk tomorrow")
        url = server.url
        offline.flush()
        TestServer.until { queue.all().isEmpty() }
        assertTrue(server.log.first { it.first == "POST /todos/quick" }.second.getLong("at") in before..before + 5)
        // "Tomorrow" on a notification may go out hours later without asking, with its own time
        val op = BackgroundSends.remind("m1", "Remind me tomorrow: x", clock)
        queue.upsert(op)
        assertEquals(listOf(op), BackgroundSends.due(queue.all(), clock + 5 * OfflineLogic.OLD_MS))
        BackgroundSends.trySend(Api(url, "t"), queue, op)
        assertEquals(clock / 1000, server.log.last { it.first == "POST /chat" }.second.getLong("at"))
        server.close()
    }

    // --- 8: deleting what the server may already have ---

    @Test fun deletingAnItemWhoseAddMayHaveArrivedTakesItBackThereToo() {
        val shop = Shop(ids = true)
        val k = KitchenController(scope, { Api(url, "t") }, {}, S).also { it.offline = offline }
        collect(k.undo)
        shop.server.lose = true
        url = shop.server.url
        k.addShopping("Milk", null, null)
        TestServer.until { shop.rows.size == 1 && queue.all().single().tried }
        k.removeShopping(k.state.value.shopping.single().id)
        assertTrue(k.state.value.shopping.isEmpty())
        shop.server.lose = false
        TestServer.until { undos.isNotEmpty() }
        undos.removeAt(0).undo() // taken back in time: it is there once
        TestServer.until { queue.all().isEmpty() }
        assertEquals(listOf("Milk 1 l"), shop.rows.map { it.second })
        TestServer.until { k.state.value.shopping.singleOrNull()?.id == 1 }

        shop.server.lose = true
        k.addShopping("Eggs", null, null)
        TestServer.until { shop.rows.size == 2 && queue.all().single().tried }
        k.removeShopping(k.state.value.shopping.first { it.text == "Eggs" }.id)
        shop.server.lose = false
        later()
        TestServer.until { queue.all().isEmpty() }
        assertEquals(listOf("Milk 1 l"), shop.rows.map { it.second })
        shop.server.close()
    }

    @Test fun deletingATodoOrListItemWhoseAddMayHaveArrived() {
        val server = Server { r, _ ->
            if (r.startsWith("PUT")) 200 to """{"item":{"id":42,"text":"Tent"}}"""
            else 200 to """{"items":[],"list":{"id":"l1","name":"Trip","items":[]}}"""
        }
        val t = ToolSheetsController(scope, { Api(url, "t") }).also { it.offline = offline }
        val l = ListsController(scope, { Api(url, "t") }).also { it.offline = offline }
        l.open(ListsLogic.parseSummary(JSONObject("""{"id":"l1","name":"Trip"}""")))
        t.addTodo("One")
        l.add("Tent")
        val ids = queue.all()
        assertEquals(2, ids.size) // queued before anything is sent
        val cid = JSONObject(ids.first { it.kind == QueuedOp.TODO }.text).getString("client_id")
        ids.forEach { queue.markTried(it.id) }
        t.deleteTodo(t.todos.value.items.single().id)
        l.remove(l.state.value.detail!!.items.single().id)
        assertEquals(2, queue.all().size)
        url = server.url
        later()
        TestServer.until { queue.all().isEmpty() }
        assertTrue("DELETE /todos/by-client/$cid" in server.writes)
        assertTrue("DELETE /lists/l1/items/42" in server.writes)
        assertTrue(server.writes.none { it.startsWith("POST") })
        server.close()
    }

    @Test fun anOlderServerThatCannotCancelIsNoDeadEnd() {
        val shop = Shop(ids = false)
        url = shop.server.url
        offline.submit(QueuedOp.SHOP_EDIT, "x", ShoppingOffline.cancel(QueuedOp("x", QueuedOp.SHOPPING, """{"name":"Milk"}""", 1)).toString())
        TestServer.until { queue.all().isEmpty() }
        val todos = Server { r, _ -> if (r.startsWith("DELETE")) 404 to """{"detail":"Not Found"}""" else 200 to """{"items":[]}""" }
        url = todos.url
        offline.submit(QueuedOp.TODO, "y", JSONObject().put("op", TodosLogic.CANCEL).put("client_id", "td-1").toString())
        TestServer.until { queue.all().isEmpty() }
        shop.server.close()
        todos.close()
    }

    // --- 10: not let in, or the server tripped: later, not never ---

    @Test fun aRevokedTokenOrAServerErrorIsNoRefusal() {
        assertEquals(Verdict.LOCKED, OfflineLogic.verdict(ApiException(401, "x")))
        assertEquals(Verdict.LATER, OfflineLogic.verdict(ApiException(500, "x")))
        assertEquals(Verdict.WAIT, OfflineLogic.verdict(ApiException(429, "x")))
        assertEquals(Verdict.REFUSED, OfflineLogic.verdict(ApiException(403, "x")))
        assertEquals(listOf(5_000L, 10_000L, OfflineLogic.MAX_SLOW_MS), listOf(0, 1, 50).map(OfflineLogic::slowBackoffMs))
        var code = 401
        val server = Server { r, b -> if (b.optString("text") == "bad" || code == 401) code to """{"detail":"x"}""" else 200 to """{"notes":[],"days":[]}""" }
        url = server.url
        offline.submit(QueuedOp.NOTE, "n1", "bad")
        TestServer.until { server.writes.size == 1 }
        offline.submit(QueuedOp.NOTE, "n2", "good")
        TestServer.until { server.writes.size == 2 } // locked out: not even tried with the second one
        Thread.sleep(50)
        assertEquals(listOf(false, false), queue.all().map { it.failed })
        code = 500
        offline.flush()
        TestServer.until { queue.all().map { it.id } == listOf("n1") } // the other one went out
        assertFalse(queue.all().single().failed)
        server.close()
    }

    @Test fun aLastingErrorOnOneExpenseDoesNotBlockTheOthers() {
        val server = Server { r, b ->
            if (b.optString("uuid") == "e1" || r.contains("e1")) 500 to """{"detail":"x"}""" else 200 to """{"entries":[]}"""
        }
        url = server.url
        val box = MoneyOutbox(File(dir, "money.json"))
        for (id in listOf("e1", "e2")) box.add(MoneyOp("a-$id", "add", id, JSONObject().put("uuid", id), 1))
        box.add(MoneyOp("p-e1", "patch", "e1", JSONObject(), 2))
        MoneyController(scope, { Api(url, "t") }, box, S).flush()
        TestServer.until { box.all().map { it.id } == listOf("a-e1", "p-e1") } // in order, later
        assertTrue(server.writes.none { it.startsWith("PATCH") })
        server.close()
    }

    // --- 11: the worker sends what was entered in the app ---

    @Test fun theWorkerSendsWhatWasEnteredInTheApp() = runBlocking<Unit> {
        val server = Server { _, _ -> 200 to """{"items":[]}""" }
        ToolSheetsController(scope, { Api(url, "t") }).also { it.offline = offline }.deleteTodo(5)
        offline.submit(QueuedOp.NOTE, "n1", "a note")
        offline.submit(QueuedOp.LIST, "list:l1:7", ListsLogic.opJson("l1", itemId = 7, done = true).toString())
        offline.submit(QueuedOp.WORKOUT, "wo:1", "{}")
        assertEquals(listOf("n1", "list:l1:7"), BackgroundSends.due(queue.all(), clock).map { it.id })
        val after = clock + OfflineLogic.UNDO_MS
        BackgroundSends.due(queue.all(), after).forEach { BackgroundSends.trySend(Api(server.url, "t"), queue, it) }
        assertEquals(setOf("DELETE /todos/5", "POST /notes", "PATCH /lists/l1/items/7"), server.writes.toSet())
        assertEquals(listOf("wo:1"), queue.all().map { it.id })
        server.close()
    }

    // --- 13: editing what the other person deleted ---

    @Test fun anEditOfSomethingDeletedIsRefusedNotDropped() {
        val server = Server { r, _ -> if (r.startsWith("GET")) 200 to """{"items":[],"notes":[],"days":[]}""" else 404 to """{"detail":"gone"}""" }
        url = server.url
        val t = ToolSheetsController(scope, { Api(url, "t") }).also { it.offline = offline }
        val n = NotesController(scope, { Api(url, "t") }).also { it.offline = offline }
        t.editTodo(1, JSONObject().put("text", "new text"))
        n.edit(io.github.jarvis.companion.data.Note(3, "old", emptyList(), false, "note", "2026-12-01"), "new note")
        t.tick(2) // a tick of something deleted has nothing left to do
        TestServer.until { queue.all().size == 2 && queue.all().all { it.failed } }
        TestServer.until { t.todos.value.error == "gone" }
        assertEquals(setOf("new text", "new note"), queue.all().map { JSONObject(it.text).getString("text") }.toSet())
        server.close()
    }
}

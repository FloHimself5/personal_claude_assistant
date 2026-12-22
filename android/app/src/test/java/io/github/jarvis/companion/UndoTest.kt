package io.github.jarvis.companion

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.OutboxLogic
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.ui.KitchenController
import io.github.jarvis.companion.ui.ListsController
import io.github.jarvis.companion.ui.OfflineController
import io.github.jarvis.companion.ui.PostController
import io.github.jarvis.companion.ui.ToolSheetsController
import io.github.jarvis.companion.ui.Undo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.launch
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList

/** Undo of deletes and archives: the removal waits on disk for a moment, Undo takes it out, a restart still sends it. */
class UndoTest {
    private val dir: File = Files.createTempDirectory("undo").toFile()
    private val scope = CoroutineScope(Dispatchers.Default.limitedParallelism(1) + Job())
    @Volatile private var clock = 1_800_000_000_000L
    private val log = CopyOnWriteArrayList<String>()
    private val undos = CopyOnWriteArrayList<Undo>()
    @Volatile private var archiveCode = 200

    private fun mails(vararg ids: Int) = """{"counts":{},"mails":[${ids.joinToString { """{"id":$it,"category":"bulk","sender":"a@example.org","subject":"s$it","date":"2026-12-1${it}T08:00:00+00:00"}""" }}]}"""

    private val server = TestServer { r ->
        if (!r.startsWith("GET")) log += r
        when {
            r.startsWith("GET /kitchen/shopping") -> 200 to """{"items":[{"id":1,"text":"Milk"},{"id":2,"text":"Eggs"}]}"""
            r.startsWith("GET /kitchen") -> 200 to """{"items":[],"recipes":[]}"""
            r == "GET /todos" -> 200 to """{"items":[{"id":1,"text":"One"},{"id":2,"text":"Two"}]}"""
            r == "DELETE /todos/1" -> 200 to """{"items":[{"id":2,"text":"Two"}]}"""
            r == "GET /mail" -> 200 to mails(1, 2, 3)
            r == "POST /mail/archive" -> archiveCode to """{"archived":2,"detail":"No archive folder found"}"""
            r.startsWith("GET /lists/l1") -> 200 to """{"list":{"id":"l1","name":"Trip","items":[{"id":7,"text":"Tent"},{"id":8,"text":"Rope"}]}}"""
            else -> 200 to """{"items":[]}"""
        }
    }

    private val queue = OfflineQueue(File(dir, "queue.json"))
    private val offline = OfflineController(scope, { Api(server.url, "t") }, queue, onChatSent = {}, now = { clock })

    private fun collect(f: Flow<Undo>) {
        val ready = java.util.concurrent.CountDownLatch(1)
        scope.launch { ready.countDown(); f.collect { undos += it } }
        ready.await()
        Thread.sleep(20)
    }

    private fun undo() {
        TestServer.until { undos.isNotEmpty() }
        undos.removeAt(0).undo()
    }

    /** The undo time passes. */
    private fun later() {
        clock += OfflineLogic.UNDO_MS + 1
        offline.flush()
    }

    @After fun tearDown() {
        scope.cancel()
        server.close()
        dir.deleteRecursively()
    }

    @Test fun shopping() {
        val k = KitchenController(scope, { Api(server.url, "t") }, {}, S).also { it.offline = offline }
        collect(k.undo)
        k.refresh()
        TestServer.until { k.state.value.shopping.size == 2 && !k.state.value.loading }
        k.removeShopping(1)
        assertEquals(listOf("Eggs"), k.state.value.shopping.map { it.text })
        offline.flush()
        Thread.sleep(50)
        assertTrue(log.isEmpty()) // nothing sent yet, and the chip stays away
        assertTrue(offline.items().isEmpty())
        undo()
        assertEquals(listOf("Milk", "Eggs"), k.state.value.shopping.map { it.text })
        later()
        Thread.sleep(50)
        assertTrue(log.isEmpty())
        k.removeShopping(1)
        later()
        TestServer.until { log.toList() == listOf("POST /kitchen/shopping") && queue.all().isEmpty() }
    }

    @Test fun todo() {
        val t = ToolSheetsController(scope, { Api(server.url, "t") }).also { it.offline = offline }
        collect(t.undo)
        t.refreshTodos()
        TestServer.until { t.todos.value.items.size == 2 }
        t.deleteTodo(1)
        assertEquals(listOf(2), t.todos.value.items.map { it.id })
        undo()
        assertEquals(listOf(1, 2), t.todos.value.items.map { it.id })
        t.deleteTodo(1)
        later()
        TestServer.until { log.toList() == listOf("DELETE /todos/1") && queue.all().isEmpty() }
    }

    @Test fun listItem() {
        val l = ListsController(scope, { Api(server.url, "t") }).also { it.offline = offline }
        collect(l.undo)
        l.open(io.github.jarvis.companion.data.ListsLogic.parseSummary(org.json.JSONObject("""{"id":"l1","name":"Trip"}""")))
        TestServer.until { l.state.value.detail?.items?.size == 2 }
        l.remove(7)
        undo()
        assertEquals(listOf(7, 8), l.state.value.detail!!.items.map { it.id })
        l.remove(7)
        l.close() // leaving the page inside the undo time does not lose the delete
        later()
        TestServer.until { log.toList() == listOf("DELETE /lists/l1/items/7") }
    }

    @Test fun mail() {
        val p = PostController(scope, { Api(server.url, "t") }).also { it.offline = offline }
        collect(p.undo)
        p.refresh()
        TestServer.until { p.state.value.mails.size == 3 }
        p.archive(listOf(1, 2))
        assertEquals(listOf(3), p.state.value.mails.map { it.id })
        assertEquals(1, p.state.value.counts["bulk"])
        p.refresh()
        Thread.sleep(50)
        assertEquals(listOf(3), p.state.value.mails.map { it.id }) // a refresh does not bring them back
        val op = queue.all().single()
        assertFalse(op.text.contains("example.org") || op.text.contains("s1")) // ids only, no mail content
        assertEquals("2", OutboxLogic.fromOp(op).label)
        undo()
        assertEquals(setOf(1, 2, 3), p.state.value.mails.map { it.id }.toSet())
        // refused: the mails are back and the reason is shown
        archiveCode = 400
        p.archive(listOf(1))
        later()
        TestServer.until { p.state.value.error == "No archive folder found" && p.state.value.mails.size == 3 }
        assertTrue(queue.all().single().failed)
    }

    @Test fun aRemovalSurvivesTheAppBeingClosed() {
        offline.submitHeld(QueuedOp.SHOP_EDIT, "se:remove:1", """{"action":"remove","id":1}""")
        val again = OfflineQueue(File(dir, "queue.json"))
        val op = again.all().single()
        assertTrue(OfflineLogic.isHeld(op, clock))
        assertTrue(OfflineLogic.sendable(again.all(), clock, false).isEmpty())
        assertEquals(1, OfflineLogic.sendable(again.all(), clock + OfflineLogic.UNDO_MS, false).size)
        assertFalse(OfflineLogic.isHeld(op, clock - 86_400_000)) // clock set back a day: not held for a day
        assertTrue(offline.takeBack("se:remove:1"))
        assertFalse(offline.takeBack("se:remove:1"))
    }
}

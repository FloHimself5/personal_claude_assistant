package io.github.jarvis.companion

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.ShopEntry
import io.github.jarvis.companion.data.ShoppingOffline
import io.github.jarvis.companion.ui.KitchenController
import io.github.jarvis.companion.ui.OfflineController
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList

/** Shopping without a connection: ticks and deletes wait in the outbox, survive a restart and are not undone by a refresh. */
class ShoppingOfflineTest {
    private val dir: File = Files.createTempDirectory("shop").toFile()
    private val scopes = mutableListOf<CoroutineScope>()
    private val errors = CopyOnWriteArrayList<String>()

    @After fun tearDown() {
        scopes.forEach { it.cancel() }
        dir.deleteRecursively()
    }

    /** Moves the phone's clock, past the undo time of a delete. */
    @Volatile private var ahead = 0L

    /** One app start: a fresh queue, cache and controller on the same files. */
    private inner class App(url: String?) {
        private val scope = CoroutineScope(Dispatchers.Default.limitedParallelism(1) + Job()).also { scopes += it }
        private val api = url?.let { Api(it, "t") }
        val queue = OfflineQueue(File(dir, "queue.json"))
        val offline = OfflineController(scope, { api }, queue, onChatSent = {}, now = { System.currentTimeMillis() + ahead })
        val kitchen = KitchenController(scope, { api }, { errors += it.message.orEmpty() }, S, cache = OfflineCache(File(dir, "cache.json"))).also { it.offline = offline }
        val names get() = kitchen.state.value.shopping.map { it.text }
        fun stop() = scope.cancel()
    }

    /** A small kitchen server: [rows] is its list; every request is written to [log]. */
    private inner class Kitchen(vararg names: String) {
        val rows = CopyOnWriteArrayList(names.mapIndexed { i, n -> i + 1 to n })
        val log = CopyOnWriteArrayList<String>()
        @Volatile var refuse = false
        @Volatile var onPost: () -> Unit = {}
        private fun list() = """{"ok":true,"items":[${rows.joinToString { """{"id":${it.first},"text":"${it.second}"}""" }}]}"""
        val server = TestServer { r ->
            log += r
            when {
                r.startsWith("POST /kitchen/shopping") -> if (refuse) 400 to """{"detail":"no"}""" else { onPost(); 200 to list() }
                r.startsWith("GET /kitchen/shopping") -> 200 to list()
                else -> 200 to """{"items":[],"locations":[],"recipes":[]}"""
            }
        }
    }

    private val dead = "http://127.0.0.1:1"

    @Test fun ticksAndDeletesMadeOfflineSurviveARestartAndGoOutLater() {
        val k = Kitchen("Milk", "Bread", "Eggs")
        App(k.server.url).apply {
            kitchen.refresh()
            TestServer.until { names == listOf("Milk", "Bread", "Eggs") && !kitchen.state.value.loading }
            stop()
        }
        // no signal: the saved copy is shown with its time, changes are kept
        App(dead).apply {
            kitchen.refresh()
            TestServer.until { kitchen.state.value.offline }
            assertTrue(kitchen.state.value.asOf > 0)
            assertEquals(listOf("Milk", "Bread", "Eggs"), names)
            kitchen.check(1)
            kitchen.removeShopping(2)
            TestServer.until { names == listOf("Eggs") }
            kitchen.refresh()
            Thread.sleep(100)
            assertEquals(listOf("Eggs"), names) // not brought back by a refresh
            assertTrue(errors.isEmpty())
            stop()
        }
        // app killed and started again, still offline, then the server is back
        App(dead).apply {
            kitchen.refresh()
            TestServer.until { kitchen.state.value.offline }
            assertEquals(listOf("Eggs"), names)
            stop()
        }
        k.log.clear()
        ahead = OfflineLogic.UNDO_MS
        k.onPost = { k.rows.removeAt(0) } // first the tick of 1, then the delete of 2
        App(k.server.url).apply {
            offline.flush()
            TestServer.until { queue.all().isEmpty() }
            TestServer.until { names == listOf("Eggs") }
        }
        assertEquals(2, k.log.count { it == "POST /kitchen/shopping" })
        k.server.close()
    }

    @Test fun aRefusedTickComesBackAndIsReported() {
        val k = Kitchen("Milk")
        App(k.server.url).apply {
            kitchen.refresh()
            TestServer.until { names == listOf("Milk") }
            k.refuse = true
            kitchen.check(1)
            TestServer.until { queue.all().singleOrNull()?.failed == true && names == listOf("Milk") }
            assertEquals(listOf("no"), errors)
        }
        k.server.close()
    }

    @Test fun aListAskedForBeforeTheTickDoesNotUndoIt() {
        val gate = java.util.concurrent.CountDownLatch(1)
        val stale = """{"items":[{"id":1,"text":"Milk"}]}"""
        var gets = 0
        val server = TestServer { r ->
            when {
                r.startsWith("GET /kitchen/shopping") -> { if (gets++ > 0) gate.await(); 200 to stale }
                r.startsWith("POST") -> 200 to """{"items":[]}"""
                else -> 200 to """{"items":[],"recipes":[]}"""
            }
        }
        App(server.url).apply {
            kitchen.refresh()
            TestServer.until { names == listOf("Milk") && !kitchen.state.value.loading }
            kitchen.refresh() // this answer still has the milk
            kitchen.check(1)
            assertEquals(emptyList<String>(), names)
            gate.countDown()
            TestServer.until { queue.all().isEmpty() && !kitchen.state.value.loading }
            assertEquals(emptyList<String>(), names)
        }
        server.close()
    }

    @Test fun anItemAddedOfflineIsListedAndCanBeTickedOrDeleted() {
        App(dead).apply {
            kitchen.addShopping("Milk", 2.0, null)
            kitchen.addShopping("Bread", null, null)
            kitchen.addShopping("Eggs", null, null)
            TestServer.until { names == listOf("Milk", "Bread", "Eggs") }
            kitchen.check(kitchen.state.value.shopping[0].id)
            kitchen.removeShopping(kitchen.state.value.shopping.first { it.text == "Bread" }.id)
            TestServer.until { names == listOf("Eggs") }
            assertEquals(2, queue.all().size) // the deleted add is gone, the ticked one is still added (into stock)
            assertTrue(queue.all().first().text.contains(ShoppingOffline.BOUGHT))
        }
    }

    @Test fun overlayAndMatchingRules() {
        val rows = listOf(ShopEntry(1, "Milk", null, null, "user"), ShopEntry(2, "Bread", null, null, "user"))
        val tick = QueuedOp(ShoppingOffline.editId("check", 1), QueuedOp.SHOP_EDIT, ShoppingOffline.edit("check", 1, "Milk").toString(), 1)
        assertEquals(listOf(2), ShoppingOffline.withPending(rows, listOf(tick)).map { it.id })
        assertEquals(listOf(1, 2), ShoppingOffline.withPending(rows, listOf(tick.copy(failed = true))).map { it.id })
        assertEquals(1, ShoppingOffline.addedRow(emptyList(), rows, " milk "))
        assertEquals(2, ShoppingOffline.addedRow(rows.take(1), rows, "Loaf")) // the server used the product's name
        assertNull(ShoppingOffline.addedRow(emptyList(), rows, "Loaf")) // two candidates: never tick by guess
        assertFalse(QueuedOp.SHOP_EDIT !in QueuedOp.STATE_KINDS)
    }
}

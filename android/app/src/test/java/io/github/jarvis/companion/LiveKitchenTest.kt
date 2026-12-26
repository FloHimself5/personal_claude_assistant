package io.github.jarvis.companion

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.StockRow
import io.github.jarvis.companion.ui.KitchenController
import io.github.jarvis.companion.ui.OfflineController
import io.github.jarvis.companion.ui.Undo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch

/** The other person changes shared things while this phone still has unsent, held or travelling changes of its own. */
class LiveKitchenTest {
    private val dir: File = Files.createTempDirectory("live").toFile()
    private val scope = CoroutineScope(Dispatchers.Default.limitedParallelism(1) + Job())
    private val log = CopyOnWriteArrayList<String>()

    /** What the server has. */
    private val rows = CopyOnWriteArrayList(listOf(1 to "Milk", 2 to "Bread"))
    @Volatile private var qty = 1.0
    @Volatile private var dinner = "Soup"
    @Volatile private var ahead = 0L

    /** Runs before a request is answered; an answer here replaces the normal one. */
    @Volatile private var hook: (String) -> Pair<Int, String>? = { null }

    private fun shopping() = """{"ok":true,"items":[${rows.joinToString { """{"id":${it.first},"text":"${it.second}"}""" }}]}"""
    private fun stock() = """{"ok":true,"items":[{"id":1,"name":"Rice","location":"pantry","qty":$qty,"unit":"kg"}],"locations":["pantry"]}"""
    private fun plan() = """{"plan":{"week":"2026-12-21","end":"2026-12-27","status":"accepted","days":[{"date":"2026-12-21","weekday":"mon","kind":"recipe","recipe":{"id":1,"title":"$dinner","servings":2}}]}}"""

    private val server = TestServer(parallel = true) { r ->
        val now = when {
            "/kitchen/mealplan" in r -> plan()
            "/kitchen/shopping" in r -> shopping()
            "/kitchen/stock" in r -> stock()
            else -> """{"items":[],"recipes":[]}"""
        }
        log += r
        hook(r) ?: (200 to now) // `now` is read first: a held answer is an old one
    }

    private val offline = OfflineController(
        scope, { Api(server.url, "t") }, OfflineQueue(File(dir, "queue.json")), onChatSent = {}, now = { System.currentTimeMillis() + ahead },
    )
    private val kitchen = KitchenController(scope, { Api(server.url, "t") }, {}, S, liveGapMs = 20).also { it.offline = offline }
    private val names get() = kitchen.state.value.shopping.map { it.text }

    @After fun tearDown() {
        scope.cancel()
        server.close()
        dir.deleteRecursively()
    }

    private fun load() {
        kitchen.refresh()
        TestServer.until { kitchen.state.value.loaded && !kitchen.state.value.loading }
    }

    /** The event stream says that [areas] changed; returns when the reload asked the server and was applied or dropped. */
    private fun changed(vararg areas: String) = kitchen.live.onChanged(JSONObject("""{"areas":[${areas.joinToString { "\"$it\"" }}]}"""))

    private fun gets() = log.count { it == "GET /kitchen/shopping" }

    @Test fun aDeleteInsideItsUndoTimeDoesNotComeBack() {
        val undos = CopyOnWriteArrayList<Undo>()
        val ready = CountDownLatch(1)
        scope.launch { ready.countDown(); kitchen.undo.collect { undos += it } }
        ready.await()
        load()
        kitchen.removeShopping(1)
        rows += 3 to "Eggs" // the other person
        changed("shopping")
        TestServer.until { names == listOf("Bread", "Eggs") }
        TestServer.until { undos.isNotEmpty() }
        undos.single().undo()
        assertEquals(listOf("Milk", "Bread", "Eggs"), names)
        assertTrue(log.none { it.startsWith("POST") })
    }

    @Test fun waitingChangesStayOnTopOfTheOtherPersonsList() {
        load()
        hook = { if (it.startsWith("POST")) 503 to "{}" else null } // reads work, sending does not
        kitchen.check(1)
        kitchen.addShopping("Tea", null, null)
        TestServer.until { log.any { it.startsWith("POST") } }
        rows += 3 to "Eggs"
        rows.removeIf { it.first == 2 }
        changed("shopping")
        TestServer.until { names == listOf("Eggs", "Tea") }
        assertEquals(2, offline.state.value.pending.size)
        // the connection is back: both go out, nothing is there twice
        hook = {
            if (it.startsWith("POST")) {
                if (rows.removeIf { r -> r.first == 1 }.not()) rows += 4 to "Tea"
                200 to shopping()
            } else null
        }
        offline.flush()
        TestServer.until { offline.state.value.pending.isEmpty() }
        changed("shopping")
        TestServer.until { names == listOf("Eggs", "Tea") }
        assertEquals(listOf(3, 4), kitchen.state.value.shopping.map { it.id })
    }

    @Test fun anAddWhoseAnswerWasLostIsNotShownTwice() {
        load()
        hook = { if (it.startsWith("POST")) { if (rows.none { r -> r.second == "Tea" }) rows += 3 to "Tea"; 503 to "{}" } else null }
        kitchen.addShopping("Tea", null, null)
        TestServer.until { rows.size == 3 }
        val before = gets()
        changed("shopping")
        TestServer.until { gets() > before && names.count { it == "Tea" } == 1 && kitchen.state.value.shopping.last().id == 3 }
        assertEquals(listOf("Milk", "Bread", "Tea"), names)
        assertEquals(1, offline.state.value.pending.size) // still waits, and goes again with the same id
    }

    @Test fun aListThatCrossedAnOwnChangeIsDroppedAndAskedForAgain() {
        load()
        val asked = CountDownLatch(1)
        val gate = CountDownLatch(1)
        var first = true
        hook = {
            if (it == "GET /kitchen/shopping" && first) {
                first = false
                val old = shopping()
                asked.countDown()
                gate.await()
                200 to old
            } else if (it.startsWith("POST")) {
                rows.removeIf { r -> r.first == 1 }
                200 to shopping()
            } else null
        }
        changed("shopping")
        asked.await()
        kitchen.check(1) // the list on its way still has the milk
        TestServer.until { offline.state.value.pending.isEmpty() }
        rows += 3 to "Eggs"
        val seen = CopyOnWriteArrayList<List<String>>()
        scope.launch { kitchen.state.collect { seen += it.shopping.map { r -> r.text } } }
        gate.countDown()
        TestServer.until { names == listOf("Bread", "Eggs") }
        assertTrue(seen.none { "Milk" in it })
    }

    @Test fun aStockOrPlanAnswerFromBeforeAnEditDoesNotUndoIt() {
        load()
        kitchen.week.refresh()
        TestServer.until { kitchen.week.state.value.plan != null }
        val asked = CountDownLatch(2)
        val gate = CountDownLatch(1)
        val held = CopyOnWriteArrayList(listOf("GET /kitchen/stock", "GET /kitchen/mealplan"))
        hook = {
            if (held.remove(it)) {
                val old = if ("stock" in it) stock() else plan()
                asked.countDown()
                if ("stock" in it) gate.await()
                200 to old
            } else if (it == "POST /kitchen/stock") { qty = 5.0; 200 to stock() }
            else if (it.startsWith("POST /kitchen/mealplan")) { dinner = "Pasta"; 200 to plan() }
            else null
        }
        changed("stock")
        TestServer.until { asked.count == 1L }
        kitchen.setQty(StockRow(1, "Rice", "pantry", 1.0, "kg", null, null), 5.0)
        kitchen.week.swap("2026-12-21")
        TestServer.until { kitchen.state.value.stock.single().qty == 5.0 && kitchen.week.state.value.plan!!.days[0].recipe!!.title == "Pasta" }
        val seen = CopyOnWriteArrayList<Double>()
        scope.launch { kitchen.state.collect { seen += it.stock.single().qty } }
        gate.countDown()
        TestServer.until { held.isEmpty() || log.count { it == "GET /kitchen/mealplan" } >= 2 }
        Thread.sleep(150)
        assertTrue(seen.all { it == 5.0 })
        assertEquals("Pasta", kitchen.week.state.value.plan!!.days[0].recipe!!.title)
    }

    @Test fun aPlanThatCrossedAnEditIsAskedForAgain() {
        load()
        kitchen.week.refresh()
        TestServer.until { kitchen.week.state.value.plan != null }
        val asked = CountDownLatch(1)
        val gate = CountDownLatch(1)
        var first = true
        hook = {
            if (it == "GET /kitchen/mealplan" && first) {
                first = false
                val old = plan()
                asked.countDown()
                gate.await()
                200 to old
            } else if (it.startsWith("POST")) { dinner = "Pasta"; 200 to plan() } else null
        }
        changed("mealplan")
        asked.await()
        kitchen.week.swap("2026-12-21")
        TestServer.until { kitchen.week.state.value.plan!!.days[0].recipe!!.title == "Pasta" }
        dinner = "Curry" // the other person, right after
        gate.countDown()
        TestServer.until { kitchen.week.state.value.plan!!.days[0].recipe!!.title == "Curry" }
        assertEquals(3, log.count { it == "GET /kitchen/mealplan" })
    }

    @Test fun theUndoTimeEndsWithADeleteAlsoAfterLiveReloads() {
        load()
        kitchen.removeShopping(1)
        changed("shopping")
        TestServer.until { gets() == 2 }
        hook = { if (it.startsWith("POST")) { rows.removeIf { r -> r.first == 1 }; 200 to shopping() } else null }
        ahead = OfflineLogic.UNDO_MS + 1
        offline.flush()
        TestServer.until { offline.state.value.pending.isEmpty() && names == listOf("Bread") }
        assertEquals(1, log.count { it.startsWith("POST") })
    }
}

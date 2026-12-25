package io.github.jarvis.companion

import io.github.jarvis.companion.capture.CaptureOutbox.Outcome
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.BackgroundSends
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.OutboxLogic
import io.github.jarvis.companion.data.PurchaseItem
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.ShoppingOffline
import io.github.jarvis.companion.ui.BriefController
import io.github.jarvis.companion.ui.InboxController
import io.github.jarvis.companion.ui.KitchenController
import io.github.jarvis.companion.ui.NotesController
import io.github.jarvis.companion.ui.OfflineController
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList

/** Writes that used to disappear or fail without a word: notification replies, widget ticks, quick expense, journal, ideas, brief. */
class BackgroundSendsTest {
    private val dir: File = Files.createTempDirectory("sends").toFile()
    private val scope = CoroutineScope(Dispatchers.Default.limitedParallelism(1) + Job())
    private val dead = Api("http://127.0.0.1:1", "t")
    private val file = File(dir, "queue.json")
    private val errors = CopyOnWriteArrayList<String>()

    @After fun tearDown() {
        scope.cancel()
        dir.deleteRecursively()
    }

    @Test fun theWorkerSendsWhatWaitsOnceAndKeepsRefusals() = runBlocking<Unit> {
        val q = OfflineQueue(file)
        val now = 1_800_000_000_000
        q.upsert(BackgroundSends.reply("r1", "on my way", "m7", now))
        q.upsert(QueuedOp("e1", QueuedOp.EXPENSE, """{"uuid":"e1","description":"Coffee","amount_cents":320}""", now))
        q.upsert(QueuedOp("se:check:4", QueuedOp.SHOP_EDIT, ShoppingOffline.edit("check", 4, "Milk").toString(), now))
        q.upsert(QueuedOp("w1", QueuedOp.WORKOUT, "{}", now)) // needs the app itself
        assertEquals("Coffee", OutboxLogic.fromOp(q.get("e1")!!).label)
        val due = BackgroundSends.due(q.all(), now)
        assertEquals(listOf("r1", "e1", "se:check:4"), due.map { it.id })
        // a day-old message is asked about in the app, an expense carries its own date
        assertEquals(listOf("e1", "se:check:4"), BackgroundSends.due(q.all(), now + OfflineLogic.OLD_MS + 1).map { it.id })
        assertEquals(Outcome.Later, BackgroundSends.trySend(dead, q, due[0]))
        assertEquals(4, q.all().size)

        val log = CopyOnWriteArrayList<String>()
        TestServer { r ->
            log += r
            when (r) {
                "POST /chat" -> 200 to """{"message":{"id":"m8","role":"user","text":"on my way","ts":1}}"""
                "POST /money/entries" -> 400 to """{"detail":"closed month"}"""
                "GET /kitchen/shopping" -> 200 to """{"items":[]}"""
                else -> 404 to """{"detail":"No shopping entry #4."}""" // ticked by someone else meanwhile
            }
        }.use { s ->
            val api = Api(s.url, "t")
            assertEquals(listOf(Outcome.Filed(null), Outcome.Refused("closed month"), Outcome.Filed(null)), due.map { BackgroundSends.trySend(api, q, it) })
            assertEquals(Outcome.Filed(null), BackgroundSends.trySend(api, q, due[0])) // gone from the queue: not sent again
        }
        assertEquals(listOf("POST /chat", "POST /money/entries", "POST /kitchen/shopping"), log.filter { it.startsWith("POST") })
        assertEquals(mapOf("e1" to true, "w1" to false), q.all().associate { it.id to it.failed })
    }

    @Test fun journalAndIdeasWrittenOfflineWait() {
        val offline = OfflineController(scope, { null }, OfflineQueue(file), onChatSent = {})
        val n = NotesController(scope, { dead }).also { it.offline = offline }
        n.saveJournal("2026-12-01", "first")
        TestServer.until { n.state.value.journal.singleOrNull()?.text == "first" }
        n.saveJournal("2026-12-01", "second")
        TestServer.until { n.state.value.journal.singleOrNull()?.text == "second" }
        val op = offline.queued(QueuedOp.JOURNAL).single()
        assertEquals("", JSONObject(op.text).getString("base")) // still what the server had before the first edit
        n.addIdea("a lamp")
        TestServer.until { n.state.value.ideas.singleOrNull()?.text == "a lamp" }
        n.deleteIdea(n.state.value.ideas.single())
        assertTrue(offline.queued(QueuedOp.IDEA).isEmpty())
        assertEquals(1, OfflineQueue(file).all().size)
    }

    @Test fun briefAndInboxSayWhenAWriteFailed() {
        val b = BriefController(scope, { dead }, onError = { errors += "brief" })
        b.tomorrow("buy a card")
        TestServer.until { b.state.value.unsent == "buy a card" && errors.size == 1 } // back in its field
        assertFalse(b.state.value.sent)
        b.setSwitch("weather", false)
        TestServer.until { errors.size == 2 }
        b.setMode("weather", "off")
        TestServer.until { errors.size == 3 }
        val i = InboxController(scope, { dead }, { true }, { errors += "inbox" })
        i.read(io.github.jarvis.companion.data.InboxLogic.parseAll(JSONObject("""{"items":[{"id":"d1","kind":"digest","title":"x"}]}""")).items.single())
        TestServer.until { errors.last() == "inbox" }
    }

    @Test fun scannedPurchasesSurviveARestart() {
        fun page() = KitchenController(scope, { dead }, { errors += "kitchen" }, S, cache = OfflineCache(File(dir, "cache.json")))
        val k = page()
        k.confirm(PurchaseItem("Milk", "4001", 1.5, "l"))
        k.confirm(PurchaseItem("Bread", null, null, null))
        k.submitPurchases()
        TestServer.until { errors.isNotEmpty() && !k.state.value.sending }
        val again = page()
        assertEquals(listOf(PurchaseItem("Milk", "4001", 1.5, "l"), PurchaseItem("Bread", null, null, null)), again.state.value.purchases)
        again.discardPurchases()
        assertTrue(page().state.value.purchases.isEmpty())
    }
}

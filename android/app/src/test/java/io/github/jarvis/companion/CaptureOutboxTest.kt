package io.github.jarvis.companion

import io.github.jarvis.companion.capture.CaptureLogic
import io.github.jarvis.companion.capture.CaptureOutbox
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.OutboxLogic
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList

/** Quick capture: queued before it is sent, sent once whoever sends it, kept when the server is away or refuses. */
class CaptureOutboxTest {
    private val dir: File = Files.createTempDirectory("capture").toFile()
    private fun queue() = OfflineQueue(File(dir, "queue.json"))

    @After fun tearDown() { dir.deleteRecursively() }

    @Test fun waitsWithoutAConnectionAndGoesOutAfterARestart() = runBlocking<Unit> {
        val op = CaptureOutbox.op("c1", " call Mum tomorrow 9 ", 1_800_000_000_000)
        queue().upsert(op)
        assertEquals(CaptureOutbox.Outcome.Later, CaptureOutbox.trySend(Api("http://127.0.0.1:1", "t"), queue(), op))
        val again = queue() // the app was closed
        val kept = again.all().single()
        assertEquals("call Mum tomorrow 9", JSONObject(kept.text).getString("text"))
        assertEquals(1_800_000_000L, JSONObject(kept.text).getLong("at"))
        assertEquals("call Mum tomorrow 9", OutboxLogic.fromOp(kept).label)
        // days later it still goes without asking: it carries its own time
        assertTrue(OfflineLogic.old(listOf(kept), kept.ts + 5 * OfflineLogic.OLD_MS).isEmpty())
        TestServer { 200 to """{"routed_to":"todo","undo_token":"u"}""" }.use { s ->
            val r = CaptureOutbox.trySend(Api(s.url, "t"), again, kept) as CaptureOutbox.Outcome.Filed
            assertEquals("todo", r.result?.routedTo)
        }
        assertTrue(queue().all().isEmpty())
    }

    @Test fun severalSendersSendItOnce() = runBlocking<Unit> {
        val calls = CopyOnWriteArrayList<String>()
        TestServer { calls += it; 200 to """{"routed_to":"note"}""" }.use { s ->
            val q = queue()
            val op = CaptureOutbox.op("c1", "x", 1)
            q.upsert(op)
            val out = (1..4).map { async { CaptureOutbox.post(Api(s.url, "t"), q, op) } }.awaitAll()
            assertEquals(1, out.count { it != null })
            assertEquals(1, calls.size)
        }
    }

    @Test fun aRefusalKeepsItInTheSyncList() = runBlocking<Unit> {
        TestServer { 400 to """{"detail":"text required"}""" }.use { s ->
            val q = queue()
            val op = CaptureOutbox.op("c1", "x", 1)
            q.upsert(op)
            assertEquals(CaptureOutbox.Outcome.Refused("text required"), CaptureOutbox.trySend(Api(s.url, "t"), q, op))
            assertTrue(q.all().single().failed)
            q.upsert(CaptureOutbox.op("c1", "better", 2)) // saved again from the same sheet: replaced, not doubled
            assertEquals(1, q.all().size)
            assertTrue(!q.all().single().failed)
        }
    }

    @Test fun anUnsavedShareNeverReplacesTheDraft() {
        assertEquals("typed\nshared", CaptureLogic.mergeDraft("typed", "shared "))
        assertEquals("same", CaptureLogic.mergeDraft("same", "same"))
        assertEquals("shared", CaptureLogic.mergeDraft("", "shared"))
    }
}

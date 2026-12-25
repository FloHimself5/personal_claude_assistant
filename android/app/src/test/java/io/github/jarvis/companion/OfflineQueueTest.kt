package io.github.jarvis.companion

import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.ShoppingOffline
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException

class OfflineQueueTest {
    private val day = OfflineLogic.OLD_MS
    private fun op(id: String, ts: Long, kind: String = QueuedOp.CHAT) = QueuedOp(id, kind, "t-$id", ts)

    @Test fun flushOrderIsOldestFirstAndStable() {
        val ops = listOf(op("b", 20), op("a", 10), op("c", 20))
        assertEquals(listOf("a", "b", "c"), OfflineLogic.ordered(ops).map { it.id })
    }

    @Test fun interestEditsAndReviewsAreStateKindsNeverAskedAboutWhenOld() {
        val now = 10 * day
        val ops = listOf(op("i", 0, QueuedOp.INTEREST), op("r", 0, QueuedOp.REVIEW), op("c", 0))
        assertEquals(listOf("c"), OfflineLogic.old(ops, now).map { it.id })
        assertEquals(listOf("i", "r"), OfflineLogic.sendable(ops, now, false).map { it.id })
    }

    @Test fun clearForgetsEverythingAndPersists() {
        val f = File.createTempFile("queue", ".json")
        val q = OfflineQueue(f)
        q.add(op("a", 1)); q.add(op("b", 2))
        q.clear()
        assertTrue(q.all().isEmpty())
        assertTrue(OfflineQueue(f).all().isEmpty())
        f.delete()
    }

    @Test fun noteAndListEditsAreStateKinds() {
        val now = 10 * day
        val ops = listOf(op("n", 0, QueuedOp.NOTE_EDIT), op("l", 0, QueuedOp.LIST_EDIT), op("c", 0))
        assertEquals(listOf("c"), OfflineLogic.old(ops, now).map { it.id })
        assertEquals(listOf("n", "l"), OfflineLogic.sendable(ops, now, false).map { it.id })
    }

    @Test fun backoffDoublesAndCaps() {
        assertEquals(listOf(1000L, 2000L, 4000L), (0..2).map { OfflineLogic.backoffMs(it) })
        assertEquals(OfflineLogic.MAX_BACKOFF_MS, OfflineLogic.backoffMs(30))
    }

    @Test fun idsAreUniqueAndDuplicateAddsIgnored() {
        assertTrue(OfflineLogic.newId() != OfflineLogic.newId())
        val a = op("x", 1)
        assertEquals(1, OfflineLogic.withOp(OfflineLogic.withOp(emptyList(), a), a.copy(text = "other")).size)
    }

    @Test fun oldItemsAskBeforeSending() {
        val now = 10 * day
        val ops = listOf(op("old", now - day - 1), op("fresh", now - 1000))
        assertEquals(listOf("old"), OfflineLogic.old(ops, now).map { it.id })
        assertEquals(listOf("fresh"), OfflineLogic.sendable(ops, now, oldApproved = false).map { it.id })
        assertEquals(listOf("old", "fresh"), OfflineLogic.sendable(ops, now, oldApproved = true).map { it.id })
    }

    @Test fun onlyConnectionFailuresAreQueued() {
        assertTrue(OfflineLogic.isOffline(IOException("no route")))
        assertTrue(OfflineLogic.isOffline(ApiException(503, "starting")))
        assertFalse(OfflineLogic.isOffline(ApiException(400, "bad")))
        assertFalse(OfflineLogic.isOffline(ApiException(401, "unauth")))
    }

    /** Updating the app must not lose what the version before had queued (up to 0.8.9: no "after"). */
    @Test fun queueWrittenByTheAppBeforeUndoIsReadAndSent() {
        val f = File.createTempFile("offline", ".json").also { it.deleteOnExit() }
        f.writeText(
            """[{"id":"c1","kind":"chat","text":"hello","ts":1000,"failed":false},
            {"id":"s1","kind":"shopping","text":"{\"name\":\"Milk\",\"qty\":2}","ts":1001,"failed":false},
            {"id":"le:delete:4:9","kind":"list_edit","text":"{\"op\":\"delete\",\"ref\":4,\"item_id\":9}","ts":1002,"failed":false},
            {"id":"n1","kind":"note","text":"refused","ts":1003,"failed":true}]""",
        )
        val q = OfflineQueue(f)
        q.release(2000)
        assertEquals(listOf("c1", "s1", "le:delete:4:9"), OfflineLogic.sendable(q.all(), 2000, oldApproved = false).map { it.id })
        assertTrue(q.get("n1")!!.failed)
        assertEquals("Milk", ShoppingOffline.withPending(emptyList(), q.all()).single().text)
    }

    @Test fun queueSurvivesRestartAndRemovesById() {
        val f = File.createTempFile("offline", ".json").also { it.deleteOnExit() }
        val q = OfflineQueue(f)
        q.add(op("1", 1)); q.add(op("2", 2, QueuedOp.NOTE))
        assertEquals(listOf("1", "2"), OfflineQueue(f).all().map { it.id })
        q.remove("1")
        assertEquals(listOf("2"), OfflineQueue(f).all().map { it.id })
    }
}

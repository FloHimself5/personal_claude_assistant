package io.github.jarvis.companion

import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.AsOfLogic
import io.github.jarvis.companion.data.MoneyOp
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineCacheRules
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.OutboxHub
import io.github.jarvis.companion.data.OutboxItem
import io.github.jarvis.companion.data.OutboxLogic
import io.github.jarvis.companion.data.OutboxSource
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.UploadFile
import io.github.jarvis.companion.data.UploadIndex
import io.github.jarvis.companion.data.UploadJob
import io.github.jarvis.companion.data.UploadLogic
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.time.ZoneOffset

/** The shared offline core: read cache (fresh / stale / capped / privacy), unified outbox, upload queue rules. */
class OfflineCoreTest {
    private val dir: File = Files.createTempDirectory("offcore").toFile()
    private var clock = 1_000_000L
    private fun cache(maxBytes: Int = OfflineCache.MAX_BYTES) = OfflineCache(File(dir, "c${System.nanoTime()}.json"), maxBytes)

    // ---- read cache ----

    @Test
    fun freshFetchIsStoredAndNotStale() = runBlocking {
        val c = cache()
        val r = c.cached("money/summary", 60_000, { clock }, parse = { it.length }) { "abc" }
        assertEquals(3, r.value)
        assertFalse(r.stale)
        assertEquals(clock, r.asOf)
        assertEquals("abc", c.get("money/summary"))
    }

    @Test
    fun youngCopyIsReturnedWithoutAskingTheServer() = runBlocking {
        val c = cache()
        c.put("k", "old", clock)
        clock += 10_000
        var asked = false
        val r = c.cached("k", 60_000, { clock }, parse = { it }) { asked = true; "new" }
        assertEquals("old", r.value)
        assertFalse(asked)
        assertEquals("new", c.cached("k", 60_000, { clock }, force = true, parse = { it }) { "new" }.value)
    }

    @Test
    fun offlineFallsBackToLastGoodCopyAndMarksItStale() = runBlocking {
        val c = cache()
        c.put("k", "good", 500)
        clock = 10_000_000
        val r = c.cached("k", 1_000, { clock }, parse = { it }) { throw IOException("no signal") }
        assertEquals("good", r.value)
        assertTrue(r.stale)
        assertEquals(500L, r.asOf)
    }

    @Test
    fun noCopyOrARefusalStillThrows() {
        val c = cache()
        val ioFail = runCatching { runBlocking { c.cached("none", 1, { clock }, parse = { it }) { throw IOException("x") } } }
        assertTrue(ioFail.exceptionOrNull() is IOException)
        c.put("k", "good", 1)
        val refused = runCatching { runBlocking { c.cached("k", 1, { clock }, parse = { it }) { throw ApiException(403, "no") } } }
        assertTrue(refused.exceptionOrNull() is ApiException)
    }

    @Test
    fun interestsAndLearnKeysAreCachedAndFallBackStale() = runBlocking {
        listOf("interests", "interests/for-you", "interests/shared", "learn/today", "learn/progress").forEach {
            assertTrue(it, OfflineCacheRules.allowed(it))
        }
        val c = cache()
        val raw = """{"interests":[],"kinds":[]}"""
        c.cached("interests", 1_000, { clock }, parse = { io.github.jarvis.companion.data.InterestsLogic.parse(org.json.JSONObject(it)) }) { raw }
        clock += 10_000_000
        val r = c.cached("interests", 1_000, { clock }, force = true, parse = { io.github.jarvis.companion.data.InterestsLogic.parse(org.json.JSONObject(it)) }) { throw IOException("offline") }
        assertTrue(r.stale)
        assertTrue(r.value.interests.isEmpty())
    }

    @Test
    fun mailVaultAndSecretsAreNeverCached() {
        val c = cache()
        listOf("mail/list", "inbox/mail/body", "vault/items", "token", "x/secret").forEach { c.put(it, "v") }
        listOf("mail/list", "vault/items", "token").forEach { assertNull(it, c.get(it)) }
        assertFalse(OfflineCacheRules.allowed("mail/threads"))
        assertTrue(OfflineCacheRules.allowed("money/summary"))
        c.put("health/today", "ok")
        assertEquals("ok", c.get("health/today"))
    }

    @Test
    fun sizeCapDropsTheOldestEntries() {
        val c = cache(maxBytes = 1_000)
        repeat(10) { c.put("k$it", "x".repeat(300), it.toLong()) }
        assertNull(c.get("k0"))
        assertNotNull(c.get("k9"))
    }

    @Test
    fun clearPrefixAndPersistence() {
        val f = File(dir, "p.json")
        val c = OfflineCache(f)
        c.put("a/1", "1"); c.put("a/2", "2"); c.put("b", "3")
        c.clearPrefix("a/")
        val again = OfflineCache(f)
        assertNull(again.get("a/1"))
        assertEquals("3", again.get("b"))
    }

    @Test
    fun asOfShowsLocalTime() {
        val t = java.time.LocalDateTime.of(2026, 12, 1, 14, 32).toInstant(ZoneOffset.UTC).toEpochMilli()
        assertEquals("14:32", AsOfLogic.hm(t, ZoneOffset.UTC))
        assertTrue(AsOfLogic.visible(true))
        assertFalse(AsOfLogic.visible(false))
    }

    // ---- outbox ----

    @Test
    fun refusedOpsStayForRetryAndAreNotSentUntilThen() {
        val q = OfflineQueue(File(dir, "q.json"))
        val a = QueuedOp("a", QueuedOp.NOTE, "milk", 1)
        val b = QueuedOp("b", QueuedOp.CHAT, "hi", 2)
        q.add(a); q.add(b)
        q.setFailed("a", true)
        assertEquals(listOf("b"), OfflineLogic.sendable(q.all(), 10, false).map { it.id })
        assertTrue(OfflineQueue(File(dir, "q.json")).get("a")!!.failed) // persisted
        q.setFailed("a", false)
        assertEquals(listOf("a", "b"), OfflineLogic.sendable(q.all(), 10, false).map { it.id })
        // a newer version of the same op (upsert) clears the failed mark
        q.setFailed("b", true)
        q.upsert(b.copy(text = "hi again"))
        assertFalse(q.get("b")!!.failed)
    }

    @Test
    fun failedOldOpsDoNotAskForApprovalAgain() {
        val old = QueuedOp("a", QueuedOp.CHAT, "x", 0, failed = true)
        assertFalse(OfflineLogic.isOld(old, OfflineLogic.OLD_MS + 5))
    }

    private class Src(override val name: String, var list: List<OutboxItem>) : OutboxSource {
        val retried = mutableListOf<String>()
        override fun items() = list
        override fun retry(id: String) { retried += id }
        override fun discard(id: String) { list = list.filterNot { it.id == id } }
    }

    @Test
    fun hubMergesSourcesOldestFirstAndRoutesRetryDiscard() {
        val a = Src("offline", listOf(OutboxItem("offline", "n1", "note", "milk", 20)))
        val m = Src("money", listOf(OutboxItem("money", "m1", "money.add", "pizza", 10)))
        val stamp = File(dir, "stamp.txt")
        val hub = OutboxHub(listOf(a, m), stamp) { 5_000_000L }
        assertEquals(listOf("m1", "n1"), hub.items().map { it.id })
        hub.retry(hub.items()[0])
        assertEquals(listOf("m1"), m.retried)
        hub.discard(hub.items()[1])
        assertEquals(listOf("m1"), hub.items().map { it.id })
        assertEquals(0L, hub.lastSynced)
        hub.markSynced()
        assertEquals(5_000_000L, OutboxHub(listOf(a), stamp).lastSynced) // survives a restart
    }

    @Test
    fun chipShowsCountFailedAndAgeOnlyWhileSomethingWaits() {
        assertNull(OutboxLogic.chip(emptyList(), 0, 1))
        val items = listOf(OutboxItem("o", "1", "chat", "a", 1), OutboxItem("o", "2", "note", "b", 2, failed = true))
        val chip = OutboxLogic.chip(items, 1_000_000, 1_000_000 + 4 * 60_000L)!!
        assertEquals(2, chip.count)
        assertEquals(1, chip.failed)
        assertEquals(4, chip.agoMin)
        assertNull(OutboxLogic.chip(items, 0, 5)!!.agoMin)
    }

    @Test
    fun labelsAreReadableAndEveryItemHasAClientId() {
        assertEquals("oat milk", OutboxLogic.label(QueuedOp.SHOPPING, JSONObject().put("name", "oat milk").toString()))
        assertEquals("a b", OutboxLogic.label(QueuedOp.NOTE, "a   b"))
        assertTrue(OutboxLogic.label(QueuedOp.CHAT, "x".repeat(200)).length <= OutboxLogic.PREVIEW)
        val money = OutboxLogic.fromMoney(MoneyOp(OfflineLogic.newId(), "add", "e1", JSONObject().put("description", "Pizza"), 5))
        assertEquals("money.add", money.kind)
        assertEquals("Pizza", money.label)
        assertTrue(OutboxLogic.hasClientId(money))
        assertTrue(OutboxLogic.hasClientId(OutboxLogic.fromOp(QueuedOp(OfflineLogic.newId(), "chat", "hi", 1))))
    }

    // ---- uploads ----

    @Test
    fun uploadOutcomes() {
        assertEquals(UploadLogic.Outcome.DONE, UploadLogic.outcome(null))
        assertEquals(UploadLogic.Outcome.RETRY, UploadLogic.outcome(IOException("x")))
        assertEquals(UploadLogic.Outcome.RETRY, UploadLogic.outcome(ApiException(503, "x")))
        assertEquals(UploadLogic.Outcome.RETRY, UploadLogic.outcome(ApiException(429, "x")))
        assertEquals(UploadLogic.Outcome.FAILED, UploadLogic.outcome(ApiException(413, "too big")))
        assertEquals(UploadLogic.Outcome.FAILED, UploadLogic.outcome(IllegalStateException()))
    }

    @Test
    fun voiceMemoQueuesTheTextWhenOnDeviceSpeechToTextWorked() {
        assertEquals(UploadLogic.VoicePlan.Text("buy milk"), UploadLogic.voicePlan("  buy milk "))
        assertEquals(UploadLogic.VoicePlan.Audio, UploadLogic.voicePlan(null))
        assertEquals(UploadLogic.VoicePlan.Audio, UploadLogic.voicePlan("   "))
    }

    @Test
    fun uploadFilesStayInsideTheUploadsFolder() {
        val n = UploadLogic.safeName("id1", "../../etc/pass wd.jpg")
        assertEquals("id1_pass_wd.jpg", n)
        assertFalse(n.contains("/"))
    }

    @Test
    fun uploadIndexPersistsJobsWithFailedFlag() {
        val f = File(dir, "u.json")
        val idx = UploadIndex(f)
        idx.add(UploadJob("j1", UploadJob.PAPERWORK, listOf(UploadFile("j1_a.jpg", "a.jpg", "image/jpeg")), "", 7))
        idx.add(UploadJob("j1", UploadJob.PHOTO, emptyList(), "", 8)) // same id: ignored
        idx.setFailed("j1", true)
        val again = UploadIndex(f).get("j1")!!
        assertTrue(again.failed)
        assertEquals(UploadJob.PAPERWORK, again.kind)
        assertEquals("j1_a.jpg", again.files.single().path)
        assertEquals("a.jpg", UploadLogic.label(again))
        assertNotNull(UploadIndex(f).remove("j1"))
        assertTrue(UploadIndex(f).all().isEmpty())
    }
}

package io.github.jarvis.companion

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.ui.ContractsController
import io.github.jarvis.companion.ui.InboxController
import io.github.jarvis.companion.ui.KitchenController
import io.github.jarvis.companion.ui.PostController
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

/** Pages without a connection say so (with the age of what they show) instead of looking empty. */
class OfflineNotEmptyTest {
    private val dir: File = Files.createTempDirectory("notempty").toFile()
    private val scope = CoroutineScope(Dispatchers.Default.limitedParallelism(1) + Job())
    @Volatile private var url = "http://127.0.0.1:1"
    private val api = { Api(url, "t") }
    private val file = File(dir, "cache.json")
    private val server = TestServer { r ->
        when (r) {
            "GET /mail" -> 200 to """{"counts":{"info":1},"mails":[{"id":1,"category":"info","sender":"a@example.org","subject":"s"}]}"""
            "GET /inbox" -> 200 to """{"items":[{"id":"mail:1","kind":"mail","title":"Reply to A","body":"private"}],"count":1}"""
            "GET /contracts" -> 200 to """{"contracts":[{"id":1,"name":"Gym","amount_cents":1990}],"totals":[],"suggestions":[]}"""
            else -> 500 to """{"detail":"boom"}"""
        }
    }

    @After fun tearDown() {
        scope.cancel()
        server.close()
        dir.deleteRecursively()
    }

    private fun offline() { url = "http://127.0.0.1:1" }

    @Test fun post() {
        val p = PostController(scope, api)
        p.refresh()
        TestServer.until { p.state.value.offline }
        assertFalse(p.state.value.loaded) // not "Nothing here."
        assertEquals(0L, p.state.value.asOf)
        assertNull(p.state.value.error)
        url = server.url
        p.refresh()
        TestServer.until { p.state.value.loaded && !p.state.value.offline }
        offline()
        p.sync()
        TestServer.until { p.state.value.offline && !p.state.value.syncing }
        assertEquals(1, p.state.value.mails.size)
        assertTrue(p.state.value.asOf > 0)
    }

    @Test fun inbox() {
        val i = InboxController(scope, api, { true }, {})
        i.refresh()
        TestServer.until { i.state.value.offline }
        assertFalse(i.state.value.loaded)
        url = server.url
        i.refresh()
        TestServer.until { i.state.value.loaded && !i.state.value.offline }
        offline()
        i.refresh()
        TestServer.until { i.state.value.offline }
        assertEquals(1, i.state.value.items.size)
        assertTrue(i.state.value.asOf > 0)
    }

    @Test fun contractsKeepACopy() {
        fun page() = ContractsController(scope, OfflineCache(file), api)
        val first = page()
        first.refresh()
        TestServer.until { first.state.value.offline }
        assertFalse(first.state.value.loaded)
        assertEquals(0L, first.state.value.asOf)
        url = server.url
        first.refresh()
        TestServer.until { first.state.value.loaded }
        offline()
        val again = page() // the app was started again without a signal
        again.refresh()
        TestServer.until { again.state.value.offline }
        assertEquals("Gym", again.state.value.data.items.single().name)
        assertTrue(again.state.value.asOf > 0)
        assertNull(again.state.value.error)
    }

    @Test fun kitchenWithoutACopySaysNotLoaded() {
        val k = KitchenController(scope, api, {}, S, cache = OfflineCache(file))
        k.refresh()
        TestServer.until { k.state.value.offline }
        assertFalse(k.state.value.loaded)
        assertEquals(0L, k.state.value.asOf)
        url = server.url // a server that answers with an error is not "offline"
        k.refresh()
        TestServer.until { k.state.value.error == "boom" }
        assertFalse(k.state.value.offline)
    }
}

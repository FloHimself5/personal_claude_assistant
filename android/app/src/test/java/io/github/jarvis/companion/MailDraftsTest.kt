package io.github.jarvis.companion

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.MailDraft
import io.github.jarvis.companion.data.MailDraftStore
import io.github.jarvis.companion.data.TextBox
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

/** Changed replies survive leaving and losing the app: sealed on disk, gone once sent or discarded. */
class MailDraftsTest {
    private val dir: File = Files.createTempDirectory("drafts").toFile()
    private val file = File(dir, "drafts.sealed")
    private val scope = CoroutineScope(Dispatchers.Default.limitedParallelism(1) + Job())

    /** Reversed text stands in for the Keystore. */
    private val box = object : TextBox {
        override fun seal(plain: String) = "!" + plain.reversed()
        override fun open(sealed: String): String { require(sealed.startsWith("!")); return sealed.drop(1).reversed() }
    }

    private val server = TestServer { r ->
        when {
            r == "GET /mail" -> 200 to """{"counts":{},"mails":[{"id":3,"category":"reply","sender":"a@example.org","subject":"Hello","date":"2026-12-10T08:00:00+00:00","summary":"s"}]}"""
            r == "GET /mail/3" -> 200 to """{"mail":{"id":3,"category":"reply","sender":"a@example.org","subject":"Hello","summary":"s"},"body":"Secret original"}"""
            r == "POST /mail/3/draft" -> 200 to """{"draft":{"to":"a@example.org","subject":"Re: Hello","body":"By Jarvis"}}"""
            r == "POST /mail/3/send" -> 200 to """{"mailto":"mailto:a@example.org"}"""
            r == "PATCH /mail/3" -> 200 to """{"mail":{"id":3}}"""
            else -> 404 to "{}"
        }
    }

    private fun post(url: String = server.url) = PostController(scope, { Api(url, "t") }, MailDraftStore(file, box))

    private fun PostController.writing(): PostController = apply {
        refresh()
        TestServer.until { state.value.mails.isNotEmpty() }
        open(state.value.mails.first())
        TestServer.until { state.value.body.isNotEmpty() }
        draft()
        TestServer.until { state.value.draft != null }
    }

    @After fun tearDown() {
        scope.cancel()
        server.close()
        dir.deleteRecursively()
    }

    @Test fun editsSurviveTheAppBeingClosedAndOnlyTheyAreKept() {
        val p = post().writing()
        p.keepEdits()
        assertFalse(file.exists()) // Jarvis' own draft is not the user's: nothing is kept
        p.editDraft("My own words")
        TestServer.until { file.exists() } // written by itself after a pause in typing
        assertFalse(file.readText().contains("My own words"))
        assertFalse(box.open(file.readText()).contains("Secret original"))

        // Android closed the app and there is no signal: the reply is listed and opens
        val again = post("http://127.0.0.1:1")
        assertEquals(setOf(3), again.state.value.unsent.keys)
        again.resume(3)
        assertEquals(MailDraft("a@example.org", "Re: Hello", "My own words"), again.state.value.draft)
        TestServer.until { again.state.value.error != null } // the mail could not be loaded, the text stays
        assertEquals("My own words", again.state.value.draft?.body)
    }

    @Test fun putAsideKeepsAndDiscardForgets() {
        val p = post().writing()
        p.editDraft("Later")
        p.putAside()
        assertNull(p.state.value.draft)
        assertTrue(3 in p.state.value.unsent)
        p.resume(3)
        assertEquals("Later", p.state.value.draft?.body)
        p.discardDraft()
        assertTrue(p.state.value.unsent.isEmpty())
        assertFalse(file.exists())
    }

    @Test fun aSentReplyIsForgottenOnlyAfterTheYes() {
        val p = post().writing()
        p.editDraft("Done")
        p.setReviewed(true)
        p.send()
        TestServer.until { p.state.value.askSent != null }
        assertTrue(file.exists())
        p.confirmSent(true)
        TestServer.until { p.state.value.unsent.isEmpty() && p.state.value.open == null }
        assertFalse(file.exists())
    }

    @Test fun aLostKeyMeansNoDraftsNotACrashAndUnpairForgets() {
        file.writeText("not sealed by this box")
        val s = MailDraftStore(file, box)
        assertTrue(s.all().isEmpty())
        s.put(1, MailDraft("a@example.org", "s", "b"))
        assertEquals(1, MailDraftStore(file, box).all().size)
        post().clear()
        assertFalse(file.exists())
        // no key at all: nothing is written in plain
        MailDraftStore(file, object : TextBox {
            override fun seal(plain: String): String = error("no keystore")
            override fun open(sealed: String): String = error("no keystore")
        }).put(1, MailDraft("a@example.org", "s", "b"))
        assertFalse(file.exists())
    }
}

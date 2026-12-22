package io.github.jarvis.companion

import io.github.jarvis.companion.capture.PendingScan
import io.github.jarvis.companion.capture.ScanKind
import io.github.jarvis.companion.capture.ScanLogic
import io.github.jarvis.companion.capture.ScanStep
import io.github.jarvis.companion.data.UploadJob
import io.github.jarvis.companion.share.ShareParser
import java.io.File
import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** "Scan" widget: camera first, receipt or letter, and a photo that is never lost. */
class ScanWidgetTest {
    @get:Rule val tmp = TemporaryFolder()

    private fun photo(name: String, text: String = name) = File(tmp.root, name).apply { writeText(text) }

    @Test fun opensTheCameraUnlessAPhotoStillWaits() {
        assertEquals(ScanStep.CAMERA, ScanLogic.start(paired = true, waiting = 0))
        assertEquals(ScanStep.ASK, ScanLogic.start(paired = true, waiting = 2))
        assertEquals(ScanStep.UNPAIRED, ScanLogic.start(paired = false, waiting = 0))
        assertEquals(ScanStep.UNPAIRED, ScanLogic.start(paired = false, waiting = 1))
    }

    @Test fun usesTheExistingFlows() {
        val receipt = ScanLogic.upload(ScanKind.RECEIPT, paperwork = true)
        assertEquals(UploadJob.PHOTO, receipt.kind)
        assertEquals(ShareParser.RECEIPT_PROMPT, receipt.text)
        assertEquals("jarvis", ScanLogic.page(receipt))
        listOf(true, null).forEach {
            val letter = ScanLogic.upload(ScanKind.LETTER, it)
            assertEquals(UploadJob.PAPERWORK, letter.kind)
            assertEquals("paperwork", ScanLogic.page(letter))
        }
        // a server without the paperwork page: through the chat, like the share sheet
        val chat = ScanLogic.upload(ScanKind.LETTER, paperwork = false)
        assertEquals(UploadJob.PHOTO, chat.kind)
        assertEquals(ShareParser.PAPERWORK_PROMPT, chat.text)
        assertEquals("jarvis", ScanLogic.page(chat))
    }

    @Test fun saysWhatHappensToThePhoto() {
        val job = UploadJob("1", UploadJob.PAPERWORK, emptyList(), "", 0)
        assertEquals(ScanStep.SENDING, ScanLogic.after(job, unreachable = false))
        assertEquals(ScanStep.WAITING, ScanLogic.after(job, unreachable = true))
        assertEquals(ScanStep.REFUSED, ScanLogic.after(job.copy(failed = true), unreachable = true))
        assertEquals(ScanStep.DONE, ScanLogic.after(null, unreachable = true)) // came back meanwhile
    }

    @Test fun keepsAllPagesInOrderAndTakesThemOver() {
        val p = PendingScan(File(tmp.root, "pending"))
        assertTrue(p.pages().isEmpty())
        val taken = (0..11).map { photo("shot$it.jpg", "page $it") }
        p.keep(taken, now = 5)
        assertEquals((0..11).map { "page $it" }, p.pages().map { it.readText() })
        assertFalse(taken.any { it.exists() })
        // still there for a new process
        assertEquals(12, PendingScan(File(tmp.root, "pending")).pages().size)
        p.clear()
        assertTrue(p.pages().isEmpty())
    }

    @Test fun aFailedCopyLeavesTheOriginals() {
        val p = PendingScan(File(tmp.root, "pending"))
        val good = photo("a.jpg")
        try {
            p.keep(listOf(good, File(tmp.root, "missing.jpg")), now = 5)
            fail("must report the missing page")
        } catch (_: IOException) {
        }
        assertTrue(good.exists())
        assertTrue("no half scan", p.pages().isEmpty())
    }
}

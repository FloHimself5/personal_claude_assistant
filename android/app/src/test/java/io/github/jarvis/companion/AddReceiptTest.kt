package io.github.jarvis.companion

import io.github.jarvis.companion.data.ContractsLogic
import io.github.jarvis.companion.data.ReceiptUpload
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AddReceiptTest {
    @Test
    fun namesTheFileByItsOwnNameOrByMimeAndTime() {
        assertEquals("bon.pdf", ReceiptUpload.fileName("bon.pdf", "application/pdf", 1L))
        assertEquals("bon.jpg", ReceiptUpload.fileName("dir/bon.jpg", null, 1L))
        assertEquals("receipt-42.jpg", ReceiptUpload.fileName(null, "image/jpeg", 42L))
        assertEquals("receipt-42.png", ReceiptUpload.fileName("  ", "image/PNG", 42L))
        assertEquals("receipt-42.jpg", ReceiptUpload.fileName(null, "weird/type", 42L))
    }

    @Test
    fun buildsTheUploadPathWithEncodedIdAndName() {
        assertEquals("/money/entries/e1/receipts?name=my%20bon.jpg", ReceiptUpload.path("e1", "my bon.jpg"))
        assertEquals("/money/entries/a%2Fb/receipts?name=x%26y.jpg", ReceiptUpload.path("a/b", "x&y.jpg"))
    }

    @Test
    fun refusesFilesOverTheServerLimit() {
        assertFalse(ReceiptUpload.tooBig(ReceiptUpload.MAX_BYTES.toLong()))
        assertTrue(ReceiptUpload.tooBig(ReceiptUpload.MAX_BYTES + 1L))
    }

    @Test
    fun readsTheReceiptsOfTheAnswerSoTheSheetShowsThemAtOnce() {
        val answer = JSONObject(
            """{"ok":true,"entry":{"id":"e1","receipts":[
              {"name":"bon.jpg","mime":"image/jpeg","size":3},{"name":"receipt-1.jpg","mime":"image/jpeg","size":9}],
              "receipts_missing":0}}""",
        )
        val r = ReceiptUpload.result(answer)
        assertEquals(listOf("bon.jpg", "receipt-1.jpg"), r.files.map { it.name })
        assertEquals(0, r.missing)
        assertEquals(0, ReceiptUpload.result(JSONObject("""{"ok":true}""")).files.size)
    }

    @Test
    fun contractCarriesItsSharedDocument() {
        val base = """{"id":3,"name":"Internet","doc":"shared:dsl.pdf"%s}"""
        val with = ContractsLogic.item(JSONObject(base.format(""","doc_file":{"name":"dsl.pdf","mime":"application/pdf"}""")))
        assertNotNull(with.docFile)
        assertEquals("dsl.pdf", with.docFile?.name)
        assertEquals("application/pdf", with.docFile?.mime)
        assertNull(ContractsLogic.item(JSONObject(base.format(""","doc_file":null"""))).docFile)
        assertNull(ContractsLogic.item(JSONObject(base.format(""))).docFile)
    }
}

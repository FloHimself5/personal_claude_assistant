package io.github.jarvis.companion

import io.github.jarvis.companion.data.MoneyParse
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test

class MoneyReceiptsTest {
    private val page = JSONObject(
        """{"entries":[
          {"id":"e1","receipts":[{"name":"bon.jpg","mime":"image/jpeg","size":11}],"receipts_missing":1},
          {"id":"e2","receipts":[]}]}""",
    )

    @Test
    fun parsesReceiptFilesAndMissingCount() {
        val r = MoneyParse.entryReceipts(page, "e1")
        assertEquals(listOf("bon.jpg"), r.files.map { it.name })
        assertEquals("image/jpeg", r.files[0].mime)
        assertEquals(1, r.missing)
    }

    @Test
    fun entryWithoutReceiptsOrUnknownIdIsEmpty() {
        assertEquals(0, MoneyParse.entryReceipts(page, "e2").files.size)
        assertEquals(0, MoneyParse.entryReceipts(page, "nope").files.size)
    }
}

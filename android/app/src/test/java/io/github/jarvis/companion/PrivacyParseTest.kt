package io.github.jarvis.companion

import io.github.jarvis.companion.data.PrivacyParse
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PrivacyParseTest {
    @Test
    fun parsesThePage() {
        val p = PrivacyParse.page(JSONObject("""{"partner": "Sam", "admin": "Alex", "you_are_admin": true, "notes": ["n1", "n2"],
            "areas": [{"key": "kitchen", "title": "Kitchen", "state": "shared", "others": "Everything", "stored": "All"}]}"""))
        assertEquals("Sam", p.partner)
        assertTrue(p.youAreAdmin)
        assertEquals(listOf("n1", "n2"), p.notes)
        assertEquals(listOf("kitchen", "shared", "Everything", "All"), p.areas.single().let { listOf(it.key, it.state, it.others, it.stored) })
        assertNull(PrivacyParse.page(JSONObject("""{"partner": null}""")).partner)
    }
}

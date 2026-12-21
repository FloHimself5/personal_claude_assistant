package io.github.jarvis.companion

import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.KitchenParse
import io.github.jarvis.companion.data.RecipeIngredient
import io.github.jarvis.companion.data.Similar
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class KitchenSimilarTest {
    private val dark = RecipeIngredient("Sojasauce (dunkel)", 10.0, "ml", false, null)
    private val noodles = RecipeIngredient("Nudeln", 200.0, "g", false, null)

    @Test fun parsesSimilarAndFindsTheStandIn() {
        val c = KitchenParse.coverage(
            JSONObject(
                """{"recipe": {"id": 3}, "share": 0.5, "servings": 2,
                "missing": [{"name": "Nudeln", "qty": 200, "unit": "g"}], "expiring": [],
                "similar": [{"want": "Sojasauce (dunkel)", "have": "helle Soja Sauce"}, {"want": "", "have": "x"}]}""",
            ),
        )
        assertEquals(listOf(Similar("Sojasauce (dunkel)", "helle Soja Sauce")), c.similar)
        assertEquals("helle Soja Sauce", KitchenFormat.similarFor(dark.copy(name = "sojasauce (DUNKEL)"), c))
        assertNull(KitchenFormat.similarFor(noodles, c))
        assertTrue(KitchenFormat.isMissing(noodles, c))
    }

    @Test fun olderServerWithoutSimilarShowsNothing() {
        val c = KitchenParse.coverage(JSONObject("""{"recipe": {"id": 3}, "share": 1.0, "servings": 2, "missing": [], "expiring": []}"""))
        assertTrue(c.similar.isEmpty())
        assertNull(KitchenFormat.similarFor(dark, c))
        assertNull(KitchenFormat.similarFor(dark, null))
    }
}

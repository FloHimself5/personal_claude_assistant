package io.github.jarvis.companion

import io.github.jarvis.companion.data.KitchenParse
import io.github.jarvis.companion.data.RecipeSearch
import io.github.jarvis.companion.data.RecipeSummary
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class KitchenRecipeSearchTest {
    private fun r(id: Int, title: String, share: Double? = null, ing: List<String> = emptyList(), aliases: List<String> = emptyList()) =
        RecipeSummary(id, title, 2, null, emptyList(), share, ing, aliases)

    private val rows = listOf(
        r(1, "zucchini-Pfanne", 0.2, listOf("Zucchini", "Reis"), listOf("Courgette")),
        r(2, "Äpfelkuchen", 0.75, listOf("Äpfel", "Mehl")),
        r(3, "Bratkartoffeln", 1.0, listOf("Kartoffeln")),
    )

    @Test fun sortsCaseAndUmlautInsensitiveAtoZ() {
        assertEquals(listOf(2, 3, 1), RecipeSearch.filter(rows, "").map { it.id })
    }

    @Test fun sortsByCookableWithTiesAtoZ() {
        val tie = rows + r(4, "Apfelmus", 0.75)
        assertEquals(listOf(3, 2, 4, 1), RecipeSearch.filter(tie, "", byCookable = true).map { it.id })
    }

    @Test fun matchesNameIngredientAndAliasIgnoringUmlautsAndCase() {
        assertEquals(listOf(2), RecipeSearch.filter(rows, "aepfel").map { it.id })
        assertEquals(listOf(2), RecipeSearch.filter(rows, "MEHL").map { it.id })
        assertEquals(listOf(1), RecipeSearch.filter(rows, " courgette ").map { it.id })
        assertEquals(emptyList<Int>(), RecipeSearch.filter(rows, "tofu").map { it.id })
    }

    @Test fun percentAndBands() {
        assertEquals(71, RecipeSearch.percent(0.714))
        assertNull(RecipeSearch.percent(null))
        assertEquals(RecipeSearch.Band.NONE, RecipeSearch.band(null))
        assertEquals(RecipeSearch.Band.LOW, RecipeSearch.band(0.3))
        assertEquals(RecipeSearch.Band.MID, RecipeSearch.band(0.5))
        assertEquals(RecipeSearch.Band.FULL, RecipeSearch.band(1.0))
    }

    @Test fun parsesNewAndOldServerRows() {
        val o = JSONObject(
            """{"recipes": [
              {"id": 1, "title": "A", "servings": 2, "time_min": null, "tags": [], "share": 0.5,
               "ingredients": ["Mehl"], "aliases": ["Flour"]},
              {"id": 2, "title": "B", "servings": 2, "tags": []}
            ]}""",
        )
        val (a, b) = KitchenParse.recipes(o)
        assertEquals(0.5, a.share!!, 1e-9)
        assertEquals(listOf("Mehl"), a.ingredients)
        assertEquals(listOf("Flour"), a.aliases)
        assertNull(b.share)
        assertEquals(emptyList<String>(), b.ingredients)
    }
}

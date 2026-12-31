package io.github.jarvis.companion

import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.KitchenParse
import io.github.jarvis.companion.data.RecipeSearch
import io.github.jarvis.companion.data.StockTakeLogic
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The stock is only the storage room: what is not kept there is "not tracked", neither there nor missing. */
class StorageOnlyTest {
    private fun detail(judged: Int) = KitchenParse.detail(
        JSONObject(
            """{"id":1,"title":"Milk rice","servings":2,"steps":[],"ingredients":[{"name":"Rice","qty":200,"unit":"g"},{"name":"Milk","qty":1,"unit":"l"}],
            "coverage":{"recipe":{"id":1},"share":1.0,"servings":2,"missing":[],"untracked":[{"name":"Milk","qty":1000,"unit":"ml"}],"judged":$judged}}""",
        ),
    )

    @Test fun anUntrackedIngredientIsNeitherMissingNorMakesItCookable() {
        val d = detail(1)
        assertFalse(KitchenFormat.cookable(d.coverage))
        assertFalse(KitchenFormat.isMissing(d.ingredients[1], d.coverage))
        assertTrue(KitchenFormat.isUntracked(d.ingredients[1], d.coverage))
        assertFalse(KitchenFormat.isUntracked(d.ingredients[0], d.coverage))
        assertFalse(d.coverage!!.unknown)
        assertTrue(detail(0).coverage!!.unknown)
    }

    @Test fun recipesNobodyKnowsAnythingAboutComeLast() {
        val rows = KitchenParse.recipes(
            JSONObject("""{"recipes":[{"id":1,"title":"A","share":0.0,"judged":0,"untracked":4},{"id":2,"title":"B","share":1.0,"judged":1,"untracked":5},{"id":3,"title":"C","share":1.0,"judged":4,"untracked":1},{"id":4,"title":"D","share":0.0,"judged":2,"untracked":0}]}"""),
        )
        assertEquals(listOf(3, 2, 4, 1), RecipeSearch.filter(rows, "", byCookable = true).map { it.id })
        assertEquals(listOf(true, false, false, false), rows.map { it.unknown })
    }

    @Test fun alwaysThereHasNoAmount() {
        val rows = KitchenParse.stock(JSONObject("""{"items":[{"id":-4,"name":"Salt","location":"storage","qty":null,"unit":"","always":true},{"id":5,"name":"Rice","location":"storage","qty":500,"unit":"g"}]}"""))
        assertEquals(listOf(true, false), rows.map { it.always })
    }

    @Test fun theStockTakeOffersOnlyThePlacesThatAreKept() {
        assertEquals(listOf("pantry", "household"), StockTakeLogic.offered(listOf("storage", "household")))
        assertEquals(StockTakeLogic.LOCATIONS, StockTakeLogic.offered(emptyList()))
    }
}

package io.github.jarvis.companion

import io.github.jarvis.companion.data.CropMath
import io.github.jarvis.companion.data.DraftLine
import io.github.jarvis.companion.data.RecipeDraftLogic
import io.github.jarvis.companion.ui.AddStep
import io.github.jarvis.companion.ui.RecipeAddUi
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Changing a saved recipe: its draft, what counts as changed, and the size photos are sent in. */
class RecipeEditTest {
    private fun draft(title: String, edit: String = "7") = RecipeDraftLogic.parse(
        JSONObject("""{"draft":{"id":"d1","edit_id":$edit,"title":"$title","ingredients":[{"name":"Oil","qty":2,"unit":"EL","optional":true,"product_id":3}]}}"""),
    )

    @Test fun theDraftKnowsItsRecipeAndKeepsUnitAndOptional() {
        assertEquals(7, draft("Soup").editId)
        assertNull(draft("Soup", "null").editId)
        val line = RecipeDraftLogic.patchBody(draft("Soup")).getJSONArray("ingredients").getJSONObject(0)
        assertEquals("EL", line.getString("unit"))
        assertTrue(line.getBoolean("optional"))
        assertFalse(RecipeDraftLogic.lineJson(DraftLine("a", "a", null, "", null, false, null, false)).has("optional"))
    }

    @Test fun changesAlreadySentStillCountUntilTheRecipeIsSaved() {
        val ui = RecipeAddUi(AddStep.Working).arrived(draft("Soup"))
        assertTrue(ui.editing)
        assertFalse(ui.edited)
        assertTrue(ui.stored(draft("Stew")).edited) // only in the draft, not yet in the recipe
        assertFalse(RecipeAddUi(AddStep.Working).arrived(draft("Soup", "null")).stored(draft("Stew", "null")).edited)
    }

    @Test fun aRecipeThatCannotBeOpenedClosesTheSheetAndSaysWhy() {
        assertEquals(RecipeAddUi(toast = "gone"), RecipeAddUi(AddStep.Working).failed(AddStep.Closed, "gone"))
    }

    @Test fun photosOnlyGetSmaller() {
        assertEquals(1600 to 1200, CropMath.within(4000, 3000, 1600))
        assertEquals(1200 to 1600, CropMath.within(3000, 4000, 1600))
        assertEquals(800 to 600, CropMath.within(800, 600, 1600))
        assertEquals(1600 to 1, CropMath.within(100_000, 10, 1600))
    }
}

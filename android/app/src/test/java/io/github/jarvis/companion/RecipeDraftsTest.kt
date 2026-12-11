package io.github.jarvis.companion

import io.github.jarvis.companion.data.ProductRef
import io.github.jarvis.companion.data.RecipeDraftLogic
import io.github.jarvis.companion.share.Destination
import io.github.jarvis.companion.share.ShareParser
import io.github.jarvis.companion.share.SharedItem
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class RecipeDraftsTest {
    private val json = """
        {"draft": {"id": "d3", "title": "Pfannkuchen", "servings": 4, "time_min": null, "tags": ["süß"],
         "steps": ["Verrühren.", "Ausbacken."], "source_url": "https://r.test/p", "origin": "link", "unsure": 1,
         "duplicate": {"id": 7, "title": "Pfannkuchen", "reason": "title"},
         "ingredients": [
           {"name": "Weizenmehl", "typed": "Mehl", "qty": 200, "unit": "g", "note": null, "unsure": false,
            "product_id": 5, "new_product": false, "match": "product"},
           {"name": "Butterkeks", "typed": "Butterkeks", "qty": null, "unit": "pcs", "note": "optional",
            "unsure": true, "product_id": null, "new_product": false, "match": "new",
            "suggestion": {"id": 9, "name": "Butter"}}
         ]}}
    """.trimIndent()

    @Test
    fun parsesDraft() {
        val d = RecipeDraftLogic.parse(JSONObject(json))
        assertEquals("d3", d.id)
        assertEquals(4, d.servings)
        assertNull(d.timeMin)
        assertEquals("title", d.duplicate?.reason)
        assertEquals(listOf("Verrühren.", "Ausbacken."), d.steps)
        val (mehl, keks) = d.lines
        assertTrue(mehl.matched)
        assertEquals("Mehl", mehl.typed)
        assertEquals(200.0, mehl.qty!!, 0.0)
        assertFalse(keks.matched)
        assertEquals(ProductRef(9, "Butter"), keks.suggestion)
        assertEquals("optional", keks.note)
    }

    @Test
    fun patchBodyKeepsChoicesAndSendsTypedLinesRaw() {
        val d = RecipeDraftLogic.parse(JSONObject(json))
        val edited = d.copy(
            timeMin = 20,
            lines = listOf(
                RecipeDraftLogic.asNew(d.lines[0]),
                RecipeDraftLogic.pick(d.lines[1], ProductRef(9, "Butter")),
                RecipeDraftLogic.retyped(d.lines[1], " 2 EL Zucker "),
            ),
        )
        val body = RecipeDraftLogic.patchBody(edited)
        assertEquals(20, body.getInt("time_min"))
        val ings = body.getJSONArray("ingredients")
        val first = ings.getJSONObject(0)
        assertTrue(first.getBoolean("new_product"))
        assertEquals("Mehl", first.getString("name"))
        assertFalse(first.has("product_id"))
        assertEquals(9, ings.getJSONObject(1).getInt("product_id"))
        assertEquals("2 EL Zucker", ings.getString(2))
        assertTrue(RecipeDraftLogic.patchBody(d.copy(timeMin = null)).isNull("time_min"))
    }

    @Test
    fun manualBodySplitsLines() {
        val b = RecipeDraftLogic.manualBody(" Rührei ", null, 10, "schnell, , Frühstück", "3 Eier\n\n- 1 Prise Salz\n", "1. Rühren\n2) Braten").getJSONObject("manual")
        assertEquals("Rührei", b.getString("title"))
        assertEquals(2, b.getInt("servings"))
        assertEquals(listOf("schnell", "Frühstück"), (0 until b.getJSONArray("tags").length()).map { b.getJSONArray("tags").getString(it) })
        assertEquals("1 Prise Salz", b.getJSONArray("ingredients").getString(1))
        assertEquals("Braten", b.getJSONArray("steps").getString(1))
    }

    @Test
    fun lineTextForRetyping() {
        val d = RecipeDraftLogic.parse(JSONObject(json))
        assertEquals("200 g Mehl", RecipeDraftLogic.lineText(d.lines[0]))
        assertEquals("Butterkeks", RecipeDraftLogic.lineText(d.lines[1]))
        assertEquals("2.5 ml Salz", RecipeDraftLogic.lineText(d.lines[0].copy(qty = 2.5, unit = "ml", typed = "Salz")))
        assertEquals("3 Eier", RecipeDraftLogic.lineText(d.lines[0].copy(qty = 3.0, unit = "pcs", typed = "Eier")))
    }

    @Test
    fun linksAndShare() {
        assertEquals("https://r.test/a?b=1", RecipeDraftLogic.linkIn("Lecker! https://r.test/a?b=1."))
        assertNull(RecipeDraftLogic.linkIn("200 g Mehl"))
        assertTrue(ShareParser.message(Destination.RECIPE, "", "https://r.test").startsWith(ShareParser.RECIPE_PROMPT))
        assertTrue(ShareParser.isImage(SharedItem("content://x", "image/jpeg")))
        assertFalse(ShareParser.isImage(SharedItem("content://x", "application/pdf")))
        val img = SharedItem("content://i", "image/png")
        val pdf = SharedItem("content://p", "application/pdf")
        assertEquals(listOf(pdf), ShareParser.recipeFiles(listOf(img, pdf)))
        assertEquals(4, ShareParser.recipeFiles(List(6) { img }).size)
        assertTrue(RecipeDraftLogic.isPdfHeader("%PDF-1.4".toByteArray()))
        assertFalse(RecipeDraftLogic.isPdfHeader("GIF8".toByteArray()))
    }

    @Test
    fun parsesListsAndPreviewLines() {
        val list = RecipeDraftLogic.parseList(JSONObject("""{"drafts": [{"id": "d1", "title": "A", "origin": "photo", "ingredients": 3}]}"""))
        assertEquals("photo", list.single().origin)
        val lines = RecipeDraftLogic.parseLines(JSONObject("""{"items": [{"name": "Mehl", "qty": 200, "unit": "g", "note": null, "unsure": false, "product_id": 2, "product_name": "Weizenmehl"}]}"""))
        assertEquals("Weizenmehl", lines.single().name)
        assertTrue(lines.single().matched)
        assertEquals(listOf(ProductRef(1, "Ei")), RecipeDraftLogic.parseProducts(JSONObject("""{"products": [{"id": 1, "name": "Ei"}]}""")))
    }
}

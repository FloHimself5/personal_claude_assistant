package io.github.jarvis.companion

import io.github.jarvis.companion.data.Coverage
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.KitchenParse
import io.github.jarvis.companion.data.Missing
import io.github.jarvis.companion.data.PriceSpark
import io.github.jarvis.companion.data.PurchaseItem
import io.github.jarvis.companion.data.RecipeIngredient
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class KitchenTest {
    @Test
    fun qtyDisplay() {
        assertEquals("500 g", KitchenFormat.qty(500.0, "g"))
        assertEquals("1.5 kg", KitchenFormat.qty(1500.0, "g"))
        assertEquals("2 l", KitchenFormat.qty(2000.0, "ml"))
        assertEquals("3 Stk", KitchenFormat.qty(3.0, "pcs"))
        assertEquals("0.25 Bund", KitchenFormat.qty(0.25, "Bund"))
        assertEquals("2", KitchenFormat.qty(2.0, null))
        assertEquals("", KitchenFormat.qty(null, "pcs"))
        assertEquals("g", KitchenFormat.qty(null, "g"))
    }

    @Test
    fun numAndParse() {
        assertEquals("1.33", KitchenFormat.num(1.3333))
        assertEquals("10", KitchenFormat.num(10.0))
        assertEquals("0", KitchenFormat.num(-0.001))
        assertEquals(1.5, KitchenFormat.parseQty("1,5")!!, 1e-9)
        assertNull(KitchenFormat.parseQty(""))
        assertNull(KitchenFormat.parseQty("abc"))
        assertNull(KitchenFormat.parseQty("0"))
        assertEquals(100.0, KitchenFormat.step("g"), 0.0)
        assertEquals(1.0, KitchenFormat.step("pcs"), 0.0)
    }

    @Test
    fun badgeAndMissing() {
        val full = Coverage(1, 1.0, 2, emptyList(), emptyList())
        val part = Coverage(1, 0.666, 2, listOf(Missing("Milch", 200.0, "ml")), emptyList())
        assertEquals("Cookable", KitchenFormat.badge(full, S))
        assertEquals("66%", KitchenFormat.badge(part, S))
        assertNull(KitchenFormat.badge(null, S))
        assertTrue(KitchenFormat.isMissing(RecipeIngredient("milch", 200.0, "ml", false, null), part))
        assertFalse(KitchenFormat.isMissing(RecipeIngredient("Mehl", 200.0, "g", false, null), part))
    }

    @Test
    fun byOtherInstance() {
        val shop = KitchenParse.shopping(JSONObject("""{"items":[{"id":1,"text":"Milch","added_by":"user","added_by_instance":"bob"},{"id":2,"text":"Eier","added_by":"user","added_by_instance":null}]}"""))
        assertEquals("bob", shop[0].addedByInstance)
        assertNull(shop[1].addedByInstance)
        assertEquals("by bob", KitchenFormat.byOther(shop[0].addedByInstance, "alice"))
        assertNull(KitchenFormat.byOther(shop[0].addedByInstance, "bob"))
        assertNull(KitchenFormat.byOther(null, "alice"))
        val stock = KitchenParse.stock(JSONObject("""{"items":[{"id":1,"name":"Reis","location":"storage","qty":1,"unit":"g","added_by_instance":"alice"}]}"""))
        assertEquals("alice", stock[0].addedByInstance)
    }

    @Test
    fun parsesResponses() {
        val shop = KitchenParse.shopping(JSONObject("""{"items":[{"id":3,"product_id":null,"text":"Milch","qty":null,"unit":null,"added_by":"auto","checked":false,"created":"x"}]}"""))
        assertEquals(3, shop[0].id)
        assertNull(shop[0].qty)
        assertNull(shop[0].unit)
        val stock = KitchenParse.stock(JSONObject("""{"items":[{"id":1,"product_id":1,"name":"Reis","location":"storage","qty":1000,"unit":"g","best_before":null,"updated":null}],"locations":["storage","fridge"]}"""))
        assertEquals("1 kg", KitchenFormat.qty(stock[0].qty, stock[0].unit))
        assertNull(stock[0].bestBefore)
        val cook = KitchenParse.cookable(JSONObject("""{"recipes":[{"recipe":{"id":7,"title":"T","servings":2,"time_min":null,"tags":[]},"score":1.1,"share":0.5,"servings":2,"missing":[{"name":"Ei","qty":2,"unit":"pcs"}],"expiring":["Milch"]}]}"""))
        assertEquals(7, cook[0].recipeId)
        assertEquals(listOf("Milch"), cook[0].expiring)
        val hit = KitchenParse.barcode(JSONObject("""{"found":true,"source":"openfoodfacts","product":{"id":1,"name":"Hafer","brand":"B","pack_qty":500,"pack_unit":"g"},"quantity":"500 g"}"""))
        assertTrue(hit.found)
        assertEquals(500.0, hit.packQty!!, 0.0)
        assertFalse(KitchenParse.barcode(JSONObject("""{"found":false,"source":null,"product":null}""")).found)
    }

    @Test
    fun purchaseJsonSkipsBlanks() {
        val o = PurchaseItem("Hafer ", "4000000000000", null, " ").json()
        assertEquals("Hafer", o.getString("name"))
        assertFalse(o.has("qty"))
        assertFalse(o.has("unit"))
    }

    @Test
    fun useItUpAndPricesParse() {
        val u = KitchenParse.useItUp(JSONObject("""{"items":[{"name":"Spinat","qty":200,"unit":"g","best_before":"2026-12-10","days_left":0}],
            "recipes":[{"recipe":{"id":4,"title":"Pfanne"},"score":1.0,"uses":["Spinat"]}]}"""))
        assertEquals(0, u.items[0].daysLeft)
        assertEquals("Pfanne", u.recipes[0].title)
        assertEquals(listOf("Spinat"), u.recipes[0].uses)
        val p = KitchenParse.prices(JSONObject("""{"series":[{"product":"Butter","unit":"kg","points":[{"date":"a","price":8.0},{"date":"b","price":10.0}],"latest":10.0,"median":9.0}]}"""))!!
        assertEquals(listOf(8.0, 10.0), p.points)
        assertNull(KitchenParse.prices(JSONObject("""{"series":[]}""")))
    }

    @Test
    fun sparklineScalesIntoUnitBox() {
        assertTrue(PriceSpark.normalize(listOf(5.0)).isEmpty())
        val n = PriceSpark.normalize(listOf(2.0, 4.0, 3.0))
        assertEquals(listOf(0f to 0f, 0.5f to 1f, 1f to 0.5f), n)
        assertEquals(0.5f, PriceSpark.normalize(listOf(3.0, 3.0))[0].second, 0f)
    }
}

package io.github.jarvis.companion

import io.github.jarvis.companion.data.CropHandle
import io.github.jarvis.companion.data.CropMath
import io.github.jarvis.companion.data.CropRect
import io.github.jarvis.companion.data.KitchenParse
import io.github.jarvis.companion.data.RecipeTile
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class KitchenRecipePhotoTest {
    @Test fun letterIsFirstLetterUppercased() {
        assertEquals("P", RecipeTile.letter("  pasta al forno"))
        assertEquals("Ä", RecipeTile.letter("äpfel"))
        assertEquals("1", RecipeTile.letter("1-pot curry"))
        assertEquals("?", RecipeTile.letter("  "))
    }

    @Test fun colourIsDeterministicAndInRange() {
        val a = RecipeTile.colorIndex("Pasta", 5)
        assertEquals(a, RecipeTile.colorIndex("Pasta", 5))
        assertEquals(a, RecipeTile.colorIndex(" pasta ", 5))
        val all = listOf("Pasta", "Curry", "Suppe", "Salat", "Brot", "Kuchen", "Risotto", "Chili").map { RecipeTile.colorIndex(it, 5) }
        assertTrue(all.all { it in 0..4 })
        assertTrue(all.toSet().size > 1)
        assertEquals(0, RecipeTile.colorIndex("x", 0))
    }

    @Test fun parsesImageAndServerSupport() {
        val with = KitchenParse.summary(JSONObject("""{"id":1,"title":"P","image":"/api/v1/kitchen/recipes/1/image?v=ab"}"""))
        assertEquals("/api/v1/kitchen/recipes/1/image?v=ab", with.image)
        assertTrue(with.photos)
        val none = KitchenParse.summary(JSONObject("""{"id":1,"title":"P","image":null}"""))
        assertNull(none.image); assertTrue(none.photos)
        val old = KitchenParse.summary(JSONObject("""{"id":1,"title":"P"}"""))
        assertNull(old.image); assertFalse(old.photos)
    }

    @Test fun viewToBitmapMapsThroughScaleAndOffset() {
        val (x, y) = CropMath.viewToBitmap(110f, 70f, 0.5f, 10f, 20f)
        assertEquals(200f, x, 0.01f); assertEquals(100f, y, 0.01f)
        assertEquals(0.5f, CropMath.fitScale(2000, 1000, 1000f, 1000f), 0.0001f)
    }

    @Test fun clampKeepsRectInsideImage() {
        val r = CropMath.clamp(CropRect(-50f, 900f, 150f, 1300f), 1000, 1000)
        assertEquals(0f, r.left, 0.01f); assertEquals(200f, r.width, 0.01f)
        assertEquals(1000f, r.bottom, 0.01f); assertEquals(400f, r.height, 0.01f)
        val tiny = CropMath.clamp(CropRect(10f, 10f, 12f, 12f), 1000, 1000, 32f)
        assertEquals(32f, tiny.width, 0.01f)
    }

    @Test fun moveAndResizeStayInBounds() {
        val r = CropRect(100f, 100f, 300f, 300f)
        val moved = CropMath.drag(r, CropHandle.MOVE, 5000f, -5000f, 1000, 800, null)
        assertEquals(CropRect(800f, 0f, 1000f, 200f), moved)
        val grown = CropMath.drag(r, CropHandle.BR, 2000f, 50f, 1000, 800, null)
        assertEquals(1000f, grown.right, 0.01f); assertEquals(350f, grown.bottom, 0.01f)
        val collapsed = CropMath.drag(r, CropHandle.L, 500f, 0f, 1000, 800, null, 48f)
        assertEquals(48f, collapsed.width, 0.01f)
    }

    @Test fun aspectLockHoldsWhileDraggingAndAtTheEdge() {
        val r = CropMath.withAspect(CropRect(0f, 0f, 1000f, 600f), 1f, 1000, 600)
        assertEquals(r.width, r.height, 0.01f); assertEquals(600f, r.width, 0.01f)
        val start = CropRect(100f, 100f, 500f, 400f) // 4:3
        val d = CropMath.drag(start, CropHandle.BR, 200f, 0f, 1000, 800, 4f / 3f)
        assertEquals(4f / 3f, d.width / d.height, 0.01f); assertEquals(100f, d.left, 0.01f)
        val edge = CropMath.drag(start, CropHandle.BR, 5000f, 0f, 1000, 800, 4f / 3f)
        assertTrue(edge.right <= 1000.01f && edge.bottom <= 800.01f)
        assertEquals(4f / 3f, edge.width / edge.height, 0.01f)
    }

    @Test fun hitFindsCornersEdgesAndInside() {
        val r = CropRect(100f, 100f, 300f, 300f)
        assertEquals(CropHandle.TL, CropMath.hit(105f, 95f, r, 20f))
        assertEquals(CropHandle.R, CropMath.hit(302f, 200f, r, 20f))
        assertEquals(CropHandle.MOVE, CropMath.hit(200f, 200f, r, 20f))
        assertNull(CropMath.hit(600f, 600f, r, 20f))
        assertTrue(CropMath.pixels(CropRect(-5f, 0f, 2000f, 10f), 100, 100).contentEquals(intArrayOf(0, 0, 100, 10)))
    }
}

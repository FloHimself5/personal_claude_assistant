package io.github.jarvis.companion

import io.github.jarvis.companion.data.StockRow
import io.github.jarvis.companion.data.StockSearch
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class StockSearchTest {
    private fun row(id: Int, name: String, loc: String, aliases: List<String> = emptyList(), brand: String? = null, cat: String? = null) =
        StockRow(id, name, loc, 1.0, "pcs", null, null, aliases, brand, cat)

    private val rows = listOf(
        row(1, "Käse", "fridge", listOf("cheese")),
        row(2, "Crème fraîche", "fridge", brand = "Acme"),
        row(3, "Erbsen", "freezer", cat = "Gemüse"),
        row(4, "Pasta", "storage"),
    )

    @Test
    fun normalizeFoldsCaseAccentsAndUmlauts() {
        assertEquals("kaese", StockSearch.normalize("KÄSE"))
        assertEquals("creme fraiche", StockSearch.normalize("Crème Fraîche"))
        assertEquals("strasse", StockSearch.normalize("Straße"))
    }

    @Test
    fun matchesNameAliasBrandCategory() {
        assertEquals(listOf(1), StockSearch.filter(rows, "kaese", null).map { it.id })
        assertEquals(listOf(1), StockSearch.filter(rows, "KÄS", null).map { it.id })
        assertEquals(listOf(1), StockSearch.filter(rows, "chees", null).map { it.id })
        assertEquals(listOf(2), StockSearch.filter(rows, "acme", null).map { it.id })
        assertEquals(listOf(3), StockSearch.filter(rows, "gemuese", null).map { it.id })
        assertEquals(4, StockSearch.filter(rows, "  ", null).size)
    }

    @Test
    fun locationCombinesWithQueryAndCounts() {
        assertEquals(listOf(2), StockSearch.filter(rows, "cr", "fridge").map { it.id })
        assertTrue(StockSearch.filter(rows, "cr", "freezer").isEmpty())
        val c = StockSearch.counts(rows, "e")
        assertEquals(3, c[null])
        assertEquals(2, c["fridge"])
    }

    @Test
    fun highlightKeepsOriginalIndices() {
        assertEquals(0..1, StockSearch.highlight("Käse", "kae"))
        assertEquals(2..3, StockSearch.highlight("Pasta", "st"))
        assertNull(StockSearch.highlight("Pasta", "xyz"))
    }
}

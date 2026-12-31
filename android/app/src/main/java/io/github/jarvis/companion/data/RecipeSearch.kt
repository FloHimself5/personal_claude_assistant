package io.github.jarvis.companion.data

/** Client-side search and order of the recipe list: name, tag, ingredient or alias; case/umlaut-insensitive. */
object RecipeSearch {
    enum class Band { NONE, LOW, MID, FULL }

    fun matches(r: RecipeSummary, query: String): Boolean {
        val q = StockSearch.normalize(query).trim()
        if (q.isEmpty()) return true
        return (listOf(r.title) + r.tags + r.ingredients + r.aliases).any { StockSearch.normalize(it).contains(q) }
    }

    /** Matching recipes, A-Z by title, or most cookable first ([byCookable], ties A-Z). */
    fun filter(rows: List<RecipeSummary>, query: String, byCookable: Boolean = false): List<RecipeSummary> {
        val az = compareBy<RecipeSummary>({ StockSearch.normalize(it.title) }, { it.id })
        val order = if (byCookable) compareByDescending<RecipeSummary> { if (it.unknown) -1.0 else it.share ?: -1.0 }.thenBy { it.untracked }.then(az) else az
        return rows.filter { matches(it, query) }.sortedWith(order)
    }

    /** Share as a whole percent ("71"); null without a share (older server). */
    fun percent(share: Double?): Int? = share?.let { (it.coerceIn(0.0, 1.0) * 100).toInt() }

    /** Colour band of the cookable chip: all there, at least half, some, none. */
    fun band(share: Double?): Band = when {
        share == null -> Band.NONE
        share >= 0.999 -> Band.FULL
        share >= 0.5 -> Band.MID
        else -> Band.LOW
    }
}

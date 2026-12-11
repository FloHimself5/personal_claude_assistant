package io.github.jarvis.companion.data

import java.text.Normalizer

/** Client-side search over the stock list: case-, accent- and German-umlaut-insensitive. */
object StockSearch {
    private val marks = Regex("\\p{Mn}+")

    /** Lowercase, ä/ö/ü/ß folded to ae/oe/ue/ss, other accents dropped ("Crème" -> "creme"). */
    fun normalize(s: String): String {
        val pre = s.lowercase()
            .replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
        return marks.replace(Normalizer.normalize(pre, Normalizer.Form.NFD), "")
    }

    private fun haystack(r: StockRow): List<String> =
        (listOf(r.name, r.brand, r.category) + r.aliases).filterNotNull().map(::normalize)

    fun matches(r: StockRow, query: String): Boolean {
        val q = normalize(query).trim()
        return q.isEmpty() || haystack(r).any { it.contains(q) }
    }

    /** Rows matching [query] (name, aliases, brand, category) in [location] (null = all). */
    fun filter(rows: List<StockRow>, query: String, location: String?): List<StockRow> =
        rows.filter { (location == null || it.location == location) && matches(it, query) }

    /** Per-location counts among rows matching [query] alone; key null = all. */
    fun counts(rows: List<StockRow>, query: String): Map<String?, Int> {
        val hit = rows.filter { matches(it, query) }
        return hit.groupingBy { it.location as String? }.eachCount() + (null to hit.size)
    }

    /** Range of [name] covered by [query] (in original text), or null. Folding is char-wise so indices stay aligned. */
    fun highlight(name: String, query: String): IntRange? {
        val q = normalize(query).trim()
        if (q.isEmpty()) return null
        val sb = StringBuilder()
        val start = IntArray(name.length + 1)
        name.forEachIndexed { i, c ->
            start[i] = sb.length
            sb.append(normalize(c.toString()))
        }
        start[name.length] = sb.length
        val at = sb.indexOf(q)
        if (at < 0) return null
        val from = (0 until name.length).first { start[it + 1] > at }
        val to = (from until name.length).first { start[it + 1] >= at + q.length }
        return from..to
    }
}

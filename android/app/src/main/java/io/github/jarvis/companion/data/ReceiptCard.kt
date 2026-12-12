package io.github.jarvis.companion.data

import org.json.JSONObject

/** One line of a structured shop receipt (`receipt-<date>.json`, schema v1). */
data class ReceiptCardItem(val name: String, val qty: Double, val unitCents: Long?, val totalCents: Long)

data class ReceiptCardData(val store: String, val date: String, val currency: String, val totalCents: Long, val items: List<ReceiptCardItem>)

/** Parsing and formatting for the native receipt card; pure, so it is unit-tested. */
object ReceiptCardLogic {
    private val JSON_NAME = Regex("""^receipt-.*\.json$""", RegexOption.IGNORE_CASE)

    fun isCardName(name: String) = JSON_NAME.matches(name)

    /** The receipts to list: a `.txt` is hidden when a json twin with the same base name exists. */
    fun listed(files: List<MoneyReceipt>): List<MoneyReceipt> {
        val twins = files.filter { isCardName(it.name) }.map { it.name.dropLast(5).lowercase() }.toSet()
        return files.filterNot { it.name.endsWith(".txt", true) && it.name.dropLast(4).lowercase() in twins }
    }

    /** Null when [text] is not a valid v1 receipt (the caller then falls back to the file viewer). */
    fun parse(text: String): ReceiptCardData? = try {
        val o = JSONObject(text)
        if (o.optInt("v", 0) != 1 || !o.has("total_cents") || !o.has("items")) {
            null
        } else {
            val arr = o.getJSONArray("items")
            val items = (0 until arr.length()).map { i ->
                val it = arr.getJSONObject(i)
                val qty = it.optDouble("qty", 1.0).takeIf { q -> q > 0 } ?: 1.0
                ReceiptCardItem(it.getString("name"), qty, if (it.has("unit_cents")) it.getLong("unit_cents") else null, it.getLong("total_cents"))
            }
            ReceiptCardData(o.optString("store"), o.optString("date"), o.optString("currency", "EUR"), o.getLong("total_cents"), items)
        }
    } catch (e: Exception) {
        null
    }

    /** "2" for pieces, "0,5" for weighed goods; null for a single piece (no marker). */
    fun qty(q: Double): String? = when {
        q == 1.0 -> null
        q == Math.rint(q) -> q.toLong().toString()
        else -> q.toString().trimEnd('0').replace('.', ',')
    }

    /** "2 × 1,25 €" when a unit price is known, else "2 ×"; null for one piece. */
    fun qtyLine(i: ReceiptCardItem, currency: String): String? {
        val q = qty(i.qty) ?: return null
        return if (i.unitCents != null) "$q × " + MoneyFormat.cents(i.unitCents, currency) else "$q ×"
    }
}

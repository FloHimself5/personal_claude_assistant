package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** One row of the server's stock-take proposal (`POST /kitchen/stocktake/analyze`). */
data class StockProposal(
    val productId: Int?,
    val name: String,
    val category: String?,
    val inStock: Double,
    val seen: Double,
    val unit: String,
    /** update | new | not_seen */
    val action: String,
    val confidence: Double,
)

/** A proposal row as edited in the check list. */
data class StockCheck(val p: StockProposal, val qty: Double, val checked: Boolean, val remove: Boolean = false) {
    val notSeen get() = p.action == "not_seen"
    val unsure get() = p.confidence < StockTakeLogic.LOW_CONFIDENCE
}

/** Proposal → check list → apply body (pure, so it is unit-tested). */
object StockTakeLogic {
    const val LOW_CONFIDENCE = 0.6
    val LOCATIONS = listOf("fridge", "freezer", "pantry", "household")

    fun parse(o: JSONObject): List<StockProposal> {
        val arr = o.optJSONArray("rows") ?: JSONArray()
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }.map {
            StockProposal(
                if (it.isNull("product_id")) null else it.optInt("product_id"),
                it.optString("name"),
                if (it.isNull("category")) null else it.optString("category").ifEmpty { null },
                it.optDouble("in_stock_qty", 0.0),
                it.optDouble("seen_qty", 0.0),
                it.optString("unit"),
                it.optString("action"),
                it.optDouble("confidence", 1.0),
            )
        }
    }

    /** Seen rows start checked at the seen quantity; not-seen rows start unchecked and are kept. */
    fun initial(rows: List<StockProposal>) =
        rows.map { StockCheck(it, it.seen, checked = it.action != "not_seen") }

    fun step(unit: String) = if (unit == "g" || unit == "ml") 50.0 else 1.0

    fun bump(qty: Double, delta: Double) = (qty + delta).coerceAtLeast(0.0)

    /** Body rows for `POST /kitchen/stocktake/apply`: checked rows set their quantity; only rows marked remove are removed. */
    fun applyRows(rows: List<StockCheck>): JSONArray {
        val out = JSONArray()
        for (r in rows) {
            val base = JSONObject().apply {
                if (r.p.productId != null) put("product_id", r.p.productId) else put("name", r.p.name)
            }
            when {
                r.notSeen && r.remove -> out.put(base.put("remove", true))
                r.notSeen || !r.checked -> Unit
                else -> out.put(base.put("qty", r.qty).put("unit", r.p.unit).apply { r.p.category?.let { put("category", it) } })
            }
        }
        return out
    }

    fun applyBody(location: String, rows: List<StockCheck>): JSONObject =
        JSONObject().put("location", location).put("rows", applyRows(rows))

    /** "3 updated, 1 new, 1 removed" from the apply summary; the strings come from the caller (localised). */
    fun summary(o: JSONObject): Triple<Int, Int, Int> {
        val s = o.optJSONObject("summary") ?: JSONObject()
        return Triple(s.optInt("updated"), s.optInt("created"), s.optInt("removed"))
    }
}

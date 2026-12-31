package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** Stock of one product at one place (`from` / `elsewhere` / duplicates). [location] is the server key. */
data class StockPlace(val location: String, val qty: Double, val unit: String)

/** A product stocked in more than one place (`GET /kitchen/duplicates`). */
data class DuplicateRow(val productId: Int, val name: String, val places: List<StockPlace>)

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
    /** Where it is stocked now when [action] is "move" (nothing here yet). */
    val from: List<StockPlace> = emptyList(),
    /** Other places that also hold it when [action] is "update". */
    val elsewhere: List<StockPlace> = emptyList(),
)

/** A proposal row as edited in the check list; [move] is the Move / Keep both toggle (Move by default). */
data class StockCheck(
    val p: StockProposal,
    val qty: Double,
    val checked: Boolean,
    val remove: Boolean = false,
    val move: Boolean = true,
) {
    val isMove get() = p.action == "move"
    val notSeen get() = p.action == "not_seen"
    val unsure get() = p.confidence < StockTakeLogic.LOW_CONFIDENCE
}

/** Proposal → check list → apply body (pure, so it is unit-tested). */
object StockTakeLogic {
    const val LOW_CONFIDENCE = 0.6
    val LOCATIONS = listOf("fridge", "freezer", "pantry", "household")

    /** The places to offer: those the server keeps ([known], "storage" is the pantry); all when it did not say. */
    fun offered(known: List<String>): List<String> =
        LOCATIONS.filter { (if (it == "pantry") "storage" else it) in known }.ifEmpty { LOCATIONS }

    fun places(a: JSONArray?): List<StockPlace> = (0 until (a?.length() ?: 0)).mapNotNull { a?.optJSONObject(it) }
        .map { StockPlace(it.optString("location"), it.optDouble("qty", 0.0), it.optString("unit")) }

    fun parseDuplicates(o: JSONObject): List<DuplicateRow> {
        val arr = o.optJSONArray("items") ?: JSONArray()
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }.map {
            DuplicateRow(it.optInt("product_id"), it.optString("name"), places(it.optJSONArray("places")))
        }
    }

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
                places(it.optJSONArray("from")),
                places(it.optJSONArray("elsewhere")),
            )
        }
    }

    /** Seen rows start checked at the seen quantity; not-seen rows start unchecked and are kept. */
    fun initial(rows: List<StockProposal>) =
        rows.map { StockCheck(it, it.seen, checked = it.action != "not_seen") }

    fun step(unit: String) = if (unit == "g" || unit == "ml") 50.0 else 1.0

    fun bump(qty: Double, delta: Double) = (qty + delta).coerceAtLeast(0.0)

    /** Body rows for `POST /kitchen/stocktake/apply`: checked rows set their quantity (move rows also say move true/false); only rows marked remove are removed. */
    fun applyRows(rows: List<StockCheck>): JSONArray {
        val out = JSONArray()
        for (r in rows) {
            val base = JSONObject().apply {
                if (r.p.productId != null) put("product_id", r.p.productId) else put("name", r.p.name)
            }
            when {
                r.notSeen && r.remove -> out.put(base.put("remove", true))
                r.notSeen || !r.checked -> Unit
                else -> out.put(
                    base.put("qty", r.qty).put("unit", r.p.unit).apply {
                        r.p.category?.let { put("category", it) }
                        if (r.isMove) put("move", r.move)
                    },
                )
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

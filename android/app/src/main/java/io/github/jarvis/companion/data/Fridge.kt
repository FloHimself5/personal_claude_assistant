package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import org.json.JSONObject

/** One fridge stock row from `GET /kitchen/fridge` (soonest best-before first, undated last). */
data class FridgeRow(
    val id: Int,
    val product: String,
    val qty: Double,
    val unit: String,
    val bestBefore: String?,
    val daysLeft: Int?,
    val expired: Boolean,
)

enum class FridgeTone { Expired, Soon, Fine, Undated }

/** Fridge "eat soon" logic: parsing, the days-left chip (label + tone). Pure, JVM-tested. */
object Fridge {
    const val SOON_DAYS = 2

    fun rows(o: JSONObject): List<FridgeRow> {
        val a = o.optJSONArray("items") ?: return emptyList()
        return (0 until a.length()).mapNotNull { i ->
            val r = a.optJSONObject(i) ?: return@mapNotNull null
            FridgeRow(
                id = r.optInt("id"),
                product = r.optString("product"),
                qty = r.optDouble("qty", 0.0),
                unit = r.optString("unit", "pcs"),
                bestBefore = r.optString("best_before").takeIf { it.isNotEmpty() && it != "null" },
                daysLeft = if (r.isNull("days_left") || !r.has("days_left")) null else r.optInt("days_left"),
                expired = r.optBoolean("expired"),
            )
        }
    }

    fun tone(daysLeft: Int?): FridgeTone = when {
        daysLeft == null -> FridgeTone.Undated
        daysLeft < 0 -> FridgeTone.Expired
        daysLeft <= SOON_DAYS -> FridgeTone.Soon
        else -> FridgeTone.Fine
    }

    /** The chip text: "Expired", "Today", "Tomorrow", "5 days", "No date". */
    fun daysLabel(daysLeft: Int?, str: Strings): String = when {
        daysLeft == null -> str.get(R.string.fridge_no_date)
        daysLeft < 0 -> str.get(R.string.fridge_expired)
        daysLeft == 0 -> str.get(R.string.fridge_today)
        daysLeft == 1 -> str.get(R.string.fridge_tomorrow)
        else -> str.get(R.string.fridge_days, daysLeft)
    }

    /** "Skyr · 2 Stk" for the row title line. */
    fun rowLabel(r: FridgeRow): String = "${r.product} · ${KitchenFormat.qty(r.qty, r.unit)}"
}

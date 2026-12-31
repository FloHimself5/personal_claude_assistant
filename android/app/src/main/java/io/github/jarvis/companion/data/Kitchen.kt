package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

/** Open shopping-list entry (`GET /kitchen/shopping`); [addedByInstance]: the Jarvis that added it (shared kitchen). */
data class ShopEntry(
    val id: Int,
    val text: String,
    val qty: Double?,
    val unit: String?,
    val addedBy: String,
    val addedByInstance: String? = null,
)

/** Stock row (`GET /kitchen/stock`); qty is in base units (g, ml, pcs or custom). */
data class StockRow(
    val id: Int,
    val name: String,
    val location: String,
    val qty: Double,
    val unit: String,
    val bestBefore: String?,
    val addedByInstance: String? = null,
    val aliases: List<String> = emptyList(),
    val brand: String? = null,
    val category: String? = null,
    /** Always at home (salt, onions): no amount is kept, [qty] says nothing. */
    val always: Boolean = false,
)

/** A recipe row; [share] (0..1 of required ingredients in stock), [ingredients] and [aliases] come from
 *  `GET /kitchen/recipes` on newer servers (older ones: null / empty, so no chip and title/tag search only). */
data class RecipeSummary(
    val id: Int,
    val title: String,
    val servings: Int,
    val timeMin: Int?,
    val tags: List<String>,
    val share: Double? = null,
    val ingredients: List<String> = emptyList(),
    val aliases: List<String> = emptyList(),
    /** Dish photo path (`/api/v1/kitchen/recipes/{id}/image?v=…`, versioned), or null: letter tile. */
    val image: String? = null,
    /** The server knows dish photos (sends `image`, even null); older ones: letter tiles only, no actions. */
    val photos: Boolean = false,
    /** How many ingredients [share] is about and how many are not tracked (stock = the storage room only); null: older server. */
    val judged: Int? = null,
    val untracked: Int = 0,
) {
    /** Nothing in it is ever kept in stock: a percentage would say something nobody knows. */
    val unknown get() = judged == 0 && untracked > 0
}

/** Placeholder tile of a recipe without a photo: first letter of the title, colour picked from the title. */
object RecipeTile {
    fun letter(title: String): String =
        title.trim().firstOrNull { it.isLetterOrDigit() }?.uppercaseChar()?.toString() ?: "?"

    /** Deterministic palette index (stable across runs and devices; case/space-insensitive). */
    fun colorIndex(title: String, paletteSize: Int): Int {
        if (paletteSize <= 0) return 0
        var h = 0
        title.trim().lowercase(Locale.ROOT).forEach { h = 31 * h + it.code }
        return Math.floorMod(h, paletteSize)
    }
}

data class Missing(val name: String, val qty: Double?, val unit: String)

/** A recipe ingredient ([want]) not in stock but covered by a similar product on the shelf ([have]). */
data class Similar(val want: String, val have: String)

/** One `/kitchen/cookable` hit (or a recipe's `coverage`). [similar] is empty on servers without families. */
data class Coverage(
    val recipeId: Int,
    val share: Double,
    val servings: Int,
    val missing: List<Missing>,
    val expiring: List<String>,
    val similar: List<Similar> = emptyList(),
    /** Names of ingredients that are never kept in stock: neither there nor missing, just not known. */
    val untracked: List<String> = emptyList(),
    val judged: Int? = null,
) {
    val unknown get() = judged == 0 && untracked.isNotEmpty()
}

data class RecipeIngredient(val name: String, val qty: Double?, val unit: String, val optional: Boolean, val note: String?)

data class RecipeDetail(
    val summary: RecipeSummary,
    val ingredients: List<RecipeIngredient>,
    val steps: List<String>,
    val coverage: Coverage?,
)

/** One stock row that expires soon (`GET /kitchen/use-it-up`); [daysLeft] < 0 = already expired. */
data class ExpiringRow(val name: String, val qty: Double, val unit: String, val bestBefore: String, val daysLeft: Int)

/** A recipe that uses expiring stock; [uses] are the ingredient names. */
data class UseItUpRecipe(val id: Int, val title: String, val uses: List<String>)

data class UseItUp(val items: List<ExpiringRow>, val recipes: List<UseItUpRecipe>)

/** Receipt unit prices of one product (`GET /kitchen/prices`): [points] oldest first, in [unit] (kg / l / Stk). */
data class PriceSeries(val product: String, val unit: String, val points: List<Double>, val latest: Double, val median: Double)

/** Result of `GET /kitchen/barcode/<ean>`. */
data class BarcodeHit(
    val found: Boolean,
    val name: String?,
    val brand: String?,
    val packQty: Double?,
    val packUnit: String?,
    val quantity: String?,
)

/** One item in a scan session, sent with `POST /kitchen/purchases`. */
data class PurchaseItem(val name: String, val barcode: String?, val qty: Double?, val unit: String?) {
    fun json(): JSONObject = JSONObject().apply {
        if (name.isNotBlank()) put("name", name.trim())
        barcode?.let { put("barcode", it) }
        qty?.let { put("qty", it) }
        unit?.takeIf { it.isNotBlank() }?.let { put("unit", it.trim()) }
    }
}

/** Sparkline geometry: points scaled into 0..1 (x left to right, y 0 = lowest price); a flat series sits in the middle. */
object PriceSpark {
    fun normalize(values: List<Double>): List<Pair<Float, Float>> {
        if (values.size < 2) return emptyList()
        val lo = values.min()
        val span = values.max() - lo
        return values.mapIndexed { i, v ->
            i / (values.size - 1).toFloat() to (if (span <= 1e-9) 0.5f else ((v - lo) / span).toFloat())
        }
    }
}

object KitchenFormat {
    /** "by bob" for a row another Jarvis instance added (shared kitchen), else null. */
    fun byOther(addedByInstance: String?, me: String): String? =
        addedByInstance?.takeIf { it.isNotBlank() && it != me }?.let { "by $it" }

    /** Human quantity: `1500 g` → "1.5 kg", `2 pcs` → "2 Stk", `null` → just the unit (or ""). */
    fun qty(qty: Double?, unit: String?): String {
        val u = unit.orEmpty().trim()
        if (qty == null) return if (u == "pcs") "" else u
        return when {
            u == "g" && qty >= 1000 -> "${num(qty / 1000)} kg"
            u == "ml" && qty >= 1000 -> "${num(qty / 1000)} l"
            u == "pcs" -> "${num(qty)} Stk"
            u.isEmpty() -> num(qty)
            else -> "${num(qty)} $u"
        }
    }

    /** Up to two decimals, trailing zeros dropped (2.0 → "2", 0.25 → "0.25", 1.333 → "1.33"). */
    fun num(v: Double): String {
        val s = String.format(Locale.ROOT, "%.2f", v).trimEnd('0').trimEnd('.')
        return if (s == "-0") "0" else s
    }

    /** Step for the +/- buttons: 100 for g/ml, 1 otherwise. */
    fun step(unit: String): Double = if (unit == "g" || unit == "ml") 100.0 else 1.0

    /** Parses a typed amount ("1,5" or "1.5"); null when blank or not a positive number. */
    fun parseQty(text: String): Double? = text.trim().replace(',', '.').toDoubleOrNull()?.takeIf { it > 0 }

    /** Badge for a recipe: "Cookable" when everything is there, else the covered percentage. */
    fun badge(c: Coverage?, s: Strings): String? = when {
        c == null || c.unknown -> null
        cookable(c) -> s.get(R.string.ui_cookable)
        else -> s.get(R.string.ui_percent, (c.share * 100).toInt())
    }

    fun cookable(c: Coverage?): Boolean = c != null && c.untracked.isEmpty() && (c.missing.isEmpty() || c.share >= 0.999)

    /** Whether nobody can say if [ing] is at home (only the storage room is known). */
    fun isUntracked(ing: RecipeIngredient, c: Coverage?): Boolean =
        c?.untracked?.any { it.equals(ing.name, ignoreCase = true) } == true

    /** Whether an ingredient is listed as missing (case-insensitive name match). */
    fun isMissing(ing: RecipeIngredient, c: Coverage?): Boolean =
        c?.missing?.any { it.name.equals(ing.name, ignoreCase = true) } == true

    /** The similar product standing in for [ing] ("helle Soja Sauce"), or null. */
    fun similarFor(ing: RecipeIngredient, c: Coverage?): String? =
        c?.similar?.firstOrNull { it.want.equals(ing.name, ignoreCase = true) }?.have
}

private fun JSONObject.str(key: String) = if (isNull(key)) "" else optString(key, "")
private fun JSONObject.strOrNull(key: String) = if (!has(key) || isNull(key)) null else optString(key).ifEmpty { null }
private fun JSONObject.dbl(key: String): Double? = if (!has(key) || isNull(key)) null else optDouble(key).takeIf { !it.isNaN() }
private fun JSONObject.intOrNull(key: String): Int? = if (!has(key) || isNull(key)) null else optInt(key)

private inline fun <T> JSONArray?.objs(f: (JSONObject) -> T): List<T> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it)?.let(f) }

private fun JSONArray?.strings(): List<String> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optString(it).ifEmpty { null } }

/**
 * The shopping list with the outbox on top: what was added, ticked or deleted on this phone and has not reached the
 * server yet. Refused changes (`failed`) are left out, so the row is back on the list and the sync chip says why.
 */
object ShoppingOffline {
    const val CHECK = "check"
    const val REMOVE = "remove"

    /** Takes back an add that may have reached the server although its answer was lost. */
    const val CANCEL = "cancel"

    /** Marks a queued add that was ticked before it went out: the sender adds it and ticks it off right after. */
    const val BOUGHT = "bought"

    fun editId(action: String, id: Int) = "se:$action:$id"

    fun edit(action: String, id: Int, name: String): JSONObject = JSONObject().put("action", action).put("id", id).put("name", name)

    fun cancel(add: QueuedOp): JSONObject =
        JSONObject().put("action", CANCEL).put("client_id", add.id).put("name", runCatching { JSONObject(add.text).str("name") }.getOrDefault(""))

    fun addOp(name: String, qty: Double?, unit: String?): JSONObject = JSONObject().put("name", name.trim()).apply {
        qty?.let { put("qty", it) }
        unit?.takeIf { it.isNotBlank() }?.let { put("unit", it.trim()) }
    }

    /** The queued add shown as row [id] (negative: not on the server yet), or null. */
    fun localAdd(ops: List<QueuedOp>, id: Int): QueuedOp? = ops.firstOrNull { it.kind == QueuedOp.SHOPPING && ListsLogic.localId(it.id) == id }

    fun withPending(server: List<ShopEntry>, ops: List<QueuedOp>): List<ShopEntry> {
        var rows = server
        for (op in ops.filter { !it.failed }) {
            val o = runCatching { JSONObject(op.text) }.getOrNull() ?: continue
            when (op.kind) {
                QueuedOp.SHOP_EDIT -> rows = if (o.str("action") == CANCEL) rows.filterNot { it.text.equals(o.str("name"), ignoreCase = true) }
                else rows.filter { it.id != o.optInt("id") }
                QueuedOp.SHOPPING -> rows = if (o.optBoolean(BOUGHT)) rows.filterNot { it.text.equals(o.str("name"), ignoreCase = true) }
                // sent without an answer: the server may have it, then its row is this one and not a second
                else if (op.tried && rows.any { it.text.equals(o.str("name"), ignoreCase = true) }) rows
                else rows + ShopEntry(ListsLogic.localId(op.id), o.str("name"), o.dbl("qty"), o.strOrNull("unit"), "user")
            }
        }
        return rows
    }

    /**
     * The row to tick for a bought item, from the server's [answer] to its add: the id it names (`added`). A server up to
     * 0.8.9 names none; then only a row with exactly this name is ours, and only on the first try ([retry] = false): later
     * it could be one the other person wrote down meanwhile. Null = not clear, nothing is ticked by guess.
     */
    fun rowToTick(answer: JSONObject, name: String, retry: Boolean): Int? {
        if (answer.has("added")) return answer.optJSONArray("added")?.optInt(0)?.takeIf { it > 0 }
        return if (retry) null else KitchenParse.shopping(answer).firstOrNull { it.text.equals(name.trim(), ignoreCase = true) }?.id
    }
}

object KitchenParse {
    fun shopping(o: JSONObject): List<ShopEntry> = o.optJSONArray("items").objs {
        ShopEntry(it.optInt("id"), it.str("text"), it.dbl("qty"), it.strOrNull("unit"), it.str("added_by"), it.strOrNull("added_by_instance"))
    }

    /** The kept scan session, written with [PurchaseItem.json]. */
    fun purchases(o: JSONObject): List<PurchaseItem> = o.optJSONArray("items").objs {
        PurchaseItem(it.str("name"), it.strOrNull("barcode"), it.dbl("qty"), it.strOrNull("unit"))
    }

    /** Cache form of the list (`GET /kitchen/shopping` shape), read back with [shopping]. */
    fun shoppingJson(rows: List<ShopEntry>): JSONObject = JSONObject().put(
        "items",
        JSONArray(rows.map { JSONObject().put("id", it.id).put("text", it.text).put("qty", it.qty).put("unit", it.unit).put("added_by", it.addedBy).put("added_by_instance", it.addedByInstance) }),
    )

    fun stock(o: JSONObject): List<StockRow> = o.optJSONArray("items").objs {
        StockRow(it.optInt("id"), it.str("name"), it.str("location"), it.dbl("qty") ?: 0.0, it.str("unit"), it.strOrNull("best_before"), it.strOrNull("added_by_instance"),
            it.optJSONArray("aliases").strings(), it.strOrNull("brand"), it.strOrNull("category"), it.optBoolean("always"))
    }

    fun useItUp(o: JSONObject) = UseItUp(
        o.optJSONArray("items").objs {
            ExpiringRow(it.str("name"), it.dbl("qty") ?: 0.0, it.str("unit"), it.str("best_before"), it.optInt("days_left"))
        },
        o.optJSONArray("recipes").objs {
            val r = it.optJSONObject("recipe")
            UseItUpRecipe(r?.optInt("id") ?: 0, r?.str("title").orEmpty(), it.optJSONArray("uses").strings())
        },
    )

    /** The first series of `{series: [...]}`, or null (Lidl receipts off, or never bought). */
    fun prices(o: JSONObject): PriceSeries? = o.optJSONArray("series").objs {
        PriceSeries(
            it.str("product"), it.str("unit"),
            it.optJSONArray("points").objs { p -> p.optDouble("price", 0.0) },
            it.optDouble("latest", 0.0), it.optDouble("median", 0.0),
        )
    }.firstOrNull()

    fun locations(o: JSONObject): List<String> = o.optJSONArray("locations").strings()

    fun summary(o: JSONObject) = RecipeSummary(
        o.optInt("id"),
        o.str("title"),
        o.optInt("servings", 2),
        o.intOrNull("time_min"),
        o.optJSONArray("tags").strings(),
        image = if (o.isNull("image")) null else o.optString("image").takeIf { it.startsWith("/") },
        photos = o.has("image"),
    )

    fun recipes(o: JSONObject): List<RecipeSummary> = o.optJSONArray("recipes").objs {
        summary(it).copy(
            share = if (it.has("share") && !it.isNull("share")) it.optDouble("share").takeIf { d -> !d.isNaN() } else null,
            ingredients = it.optJSONArray("ingredients").strings(),
            aliases = it.optJSONArray("aliases").strings(),
            judged = it.intOrNull("judged"),
            untracked = it.optInt("untracked"),
        )
    }

    fun coverage(o: JSONObject) = Coverage(
        recipeId = o.optJSONObject("recipe")?.optInt("id") ?: 0,
        share = o.optDouble("share", 0.0),
        servings = o.optInt("servings", 0),
        missing = o.optJSONArray("missing").objs { Missing(it.str("name"), it.dbl("qty"), it.str("unit")) },
        expiring = o.optJSONArray("expiring").strings(),
        similar = o.optJSONArray("similar").objs { Similar(it.str("want"), it.str("have")) }.filter { it.want.isNotBlank() && it.have.isNotBlank() },
        untracked = o.optJSONArray("untracked").objs { it.str("name") },
        judged = o.intOrNull("judged"),
    )

    fun cookable(o: JSONObject): List<Coverage> = o.optJSONArray("recipes").objs(::coverage)

    fun detail(o: JSONObject) = RecipeDetail(
        summary = summary(o),
        ingredients = o.optJSONArray("ingredients").objs {
            RecipeIngredient(it.str("name"), it.dbl("qty"), it.str("unit"), it.optBoolean("optional"), it.strOrNull("note"))
        },
        steps = o.optJSONArray("steps").strings(),
        coverage = o.optJSONObject("coverage")?.let(::coverage),
    )

    fun barcode(o: JSONObject): BarcodeHit {
        val p = o.optJSONObject("product")
        return BarcodeHit(
            found = o.optBoolean("found") && p != null,
            name = p?.strOrNull("name"),
            brand = p?.strOrNull("brand"),
            packQty = p?.dbl("pack_qty"),
            packUnit = p?.strOrNull("pack_unit"),
            quantity = o.strOrNull("quantity"),
        )
    }
}

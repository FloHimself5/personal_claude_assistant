package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** A kitchen product a recipe line can point at (`GET /kitchen/products`, a draft line's suggestion). */
data class ProductRef(val id: Int, val name: String)

/** One ingredient line of a recipe draft; [productId] links it to a kitchen product, [newProduct] = keep [name] as a new one. */
data class DraftLine(
    val name: String,
    val typed: String,
    val qty: Double?,
    val unit: String,
    val note: String?,
    val unsure: Boolean,
    val productId: Int?,
    val newProduct: Boolean,
    val suggestion: ProductRef? = null,
    /** Typed by the user ("200g Mehl"): sent as a line so the server parses and matches it. */
    val raw: Boolean = false,
    val optional: Boolean = false,
) {
    val matched get() = productId != null
}

/** "Already have X" on a draft: [reason] is source | title | similar. */
data class DraftDuplicate(val id: Int, val title: String, val reason: String)

/** A recipe draft (`/kitchen/recipe-drafts`): every intake path lands here before anything is saved. */
data class RecipeDraft(
    val id: String,
    val title: String,
    val servings: Int,
    val timeMin: Int?,
    val tags: List<String>,
    val steps: List<String>,
    val sourceUrl: String?,
    val origin: String,
    val lines: List<DraftLine>,
    val duplicate: DraftDuplicate?,
    /** The saved recipe this draft edits; saving changes it in place. Null: a new recipe. */
    val editId: Int? = null,
)

/** A pending draft in the Recipes tab list. */
data class DraftSummary(val id: String, val title: String, val origin: String, val ingredients: Int)

/** Pure JSON <-> draft rules (unit-tested). */
object RecipeDraftLogic {
    private fun str(o: JSONObject, k: String): String? = if (o.isNull(k)) null else o.optString(k).ifEmpty { null }

    private fun strings(a: JSONArray?): List<String> = (0 until (a?.length() ?: 0)).map { a!!.optString(it) }.filter { it.isNotBlank() }

    fun parse(o: JSONObject): RecipeDraft {
        val d = o.optJSONObject("draft") ?: o
        val arr = d.optJSONArray("ingredients") ?: JSONArray()
        val lines = (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }.map {
            val sug = it.optJSONObject("suggestion")
            DraftLine(
                it.optString("name"),
                it.optString("typed").ifEmpty { it.optString("name") },
                if (it.isNull("qty")) null else it.optDouble("qty"),
                it.optString("unit", "pcs"),
                str(it, "note"),
                it.optBoolean("unsure"),
                if (it.isNull("product_id")) null else it.optInt("product_id"),
                it.optBoolean("new_product"),
                sug?.let { s -> ProductRef(s.optInt("id"), s.optString("name")) },
                optional = it.optBoolean("optional"),
            )
        }
        val dup = d.optJSONObject("duplicate")?.let { DraftDuplicate(it.optInt("id"), it.optString("title"), it.optString("reason")) }
        return RecipeDraft(
            d.optString("id"),
            d.optString("title"),
            d.optInt("servings", 2),
            if (d.isNull("time_min")) null else d.optInt("time_min").takeIf { it > 0 },
            strings(d.optJSONArray("tags")),
            strings(d.optJSONArray("steps")),
            str(d, "source_url"),
            d.optString("origin"),
            lines,
            dup,
            if (d.isNull("edit_id")) null else d.optInt("edit_id"),
        )
    }

    fun parseList(o: JSONObject): List<DraftSummary> {
        val arr = o.optJSONArray("drafts") ?: JSONArray()
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }
            .map { DraftSummary(it.optString("id"), it.optString("title"), it.optString("origin"), it.optInt("ingredients")) }
    }

    /** `/kitchen/ingredients/parse` items as preview lines. */
    fun parseLines(o: JSONObject): List<DraftLine> {
        val arr = o.optJSONArray("items") ?: JSONArray()
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }.map {
            val pid = if (it.isNull("product_id")) null else it.optInt("product_id")
            val name = str(it, "product_name") ?: it.optString("name")
            DraftLine(name, it.optString("name"), if (it.isNull("qty")) null else it.optDouble("qty"), it.optString("unit", "pcs"), str(it, "note"), it.optBoolean("unsure"), pid, false)
        }
    }

    fun parseProducts(o: JSONObject): List<ProductRef> {
        val arr = o.optJSONArray("products") ?: JSONArray()
        return (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }.map { ProductRef(it.optInt("id"), it.optString("name")) }
    }

    /** The PATCH body for an edited draft (ingredients replace the list; the server re-matches and re-checks duplicates). */
    fun patchBody(d: RecipeDraft): JSONObject = JSONObject()
        .put("title", d.title)
        .put("servings", d.servings)
        .put("time_min", d.timeMin ?: JSONObject.NULL)
        .put("tags", JSONArray(d.tags))
        .put("steps", JSONArray(d.steps.filter { it.isNotBlank() }))
        .put("ingredients", JSONArray().apply { d.lines.filter { it.typed.isNotBlank() || it.name.isNotBlank() }.forEach { if (it.raw) put(it.typed) else put(lineJson(it)) } })

    fun lineJson(l: DraftLine): JSONObject = JSONObject()
        .put("name", l.name)
        .put("typed", l.typed)
        .put("qty", l.qty ?: JSONObject.NULL)
        .put("unit", l.unit)
        .put("note", l.note ?: JSONObject.NULL)
        .apply {
            if (l.productId != null) put("product_id", l.productId)
            if (l.newProduct) put("new_product", true)
            if (l.optional) put("optional", true)
        }

    /** The line pointed at another product. */
    fun pick(l: DraftLine, p: ProductRef) = l.copy(name = p.name, productId = p.id, newProduct = false, unsure = false)

    /** The line as a new product with the typed name. */
    fun asNew(l: DraftLine) = l.copy(name = l.typed.ifBlank { l.name }, productId = null, newProduct = true)

    /** A typed line ("200g Mehl") replacing [l]: the server parses and re-matches it on the next PATCH. */
    fun retyped(l: DraftLine, text: String) = l.copy(name = text.trim(), typed = text.trim(), qty = null, unit = "", note = null, productId = null, newProduct = false, suggestion = null, raw = true)

    /** The manual form body (`POST /kitchen/recipe-drafts` with `manual`); lines go through the server's local parser. */
    fun manualBody(title: String, servings: Int?, timeMin: Int?, tags: String, ingredients: String, steps: String): JSONObject =
        JSONObject().put(
            "manual",
            JSONObject()
                .put("title", title.trim())
                .put("servings", servings ?: 2)
                .put("time_min", timeMin ?: JSONObject.NULL)
                .put("tags", JSONArray(tags.split(',').map { it.trim() }.filter { it.isNotEmpty() }))
                .put("ingredients", JSONArray(ingredients.lines().map { it.trim().trimStart('-', '•', '*').trim() }.filter { it.isNotEmpty() }))
                .put("steps", JSONArray(steps.lines().map { it.trim().replace(Regex("^\\d+[.)]\\s*"), "") }.filter { it.isNotEmpty() })),
        )

    /** True when the bytes start like a PDF (`%PDF`): decides the PDF or the photo endpoint for picked files. */
    fun isPdfHeader(head: ByteArray) = head.size >= 4 && String(head, 0, 4, Charsets.ISO_8859_1) == "%PDF"

    /** The first http(s) link in shared text, or null (then the text itself is the recipe). */
    fun linkIn(text: String): String? = Regex("""https?://[^\s"'<>]+""").find(text)?.value?.trimEnd('.', ',', ')')

    /** The line as text to retype ("200 g Mehl", "3 Eier", "1 prise Salz"); base units parse back the same. */
    fun lineText(l: DraftLine): String {
        val q = l.qty?.let { if (it % 1.0 == 0.0) it.toLong().toString() else it.toString() }
        val unit = l.unit.takeUnless { it == "pcs" || it.isBlank() }
        return listOfNotNull(q, if (q != null) unit else null, l.typed.ifBlank { l.name }).joinToString(" ")
    }

    /** Save needs a title and at least one ingredient. */
    fun canSave(d: RecipeDraft) = d.title.isNotBlank() && d.lines.any { it.name.isNotBlank() }
}

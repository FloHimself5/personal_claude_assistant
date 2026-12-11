package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** One deadline in a letter: ISO [date] and what is due. */
data class PaperDeadline(val date: String, val what: String)

/** The fields read from a scanned letter (`/paperwork/...`, see docs/app-api.md); edited in the review sheet. */
data class PaperFields(
    val sender: String = "",
    val type: String = "other",
    val date: String = "",
    val deadlines: List<PaperDeadline> = emptyList(),
    val amount: Double? = null,
    val currency: String = "EUR",
    val references: List<String> = emptyList(),
    val summary: String = "",
    /** "" | reply | payment */
    val action: String = "",
)

/** A scanned letter waiting for Save / Discard. */
data class PaperDraft(val id: String, val created: String, val origin: String, val fields: PaperFields)

/** A filed letter: [path] is relative to the library root. */
data class PaperLetter(val id: Int, val path: String, val actionDone: Boolean, val fields: PaperFields)

/** An open deadline of a filed letter. */
data class PaperDeadlineItem(val date: String, val what: String, val daysLeft: Int?, val letter: PaperLetter)

/** Answer of `POST /paperwork/scan`: the draft, or (auto == "done") the letter the scan already filed itself. */
data class PaperScanResult(val draft: PaperDraft, val auto: String, val letter: PaperLetter?) {
    val filed: Boolean get() = auto == "done" && letter != null
}

/** Pure JSON <-> paperwork rules and the review form's text conversions (unit-tested). */
object PaperworkLogic {
    val TYPES = listOf("invoice", "contract", "tax", "insurance", "official", "other")
    val ACTIONS = listOf("", "reply", "payment")
    private val ISO = Regex("""\d{4}-\d{2}-\d{2}""")

    private fun strings(a: JSONArray?): List<String> =
        (0 until (a?.length() ?: 0)).map { a!!.optString(it) }.filter { it.isNotBlank() }

    fun fields(o: JSONObject?): PaperFields {
        if (o == null) return PaperFields()
        val dl = o.optJSONArray("deadlines") ?: JSONArray()
        return PaperFields(
            sender = o.optString("sender"),
            type = o.optString("type").takeIf { it in TYPES } ?: "other",
            date = o.optString("date"),
            deadlines = (0 until dl.length()).mapNotNull { dl.optJSONObject(it) }
                .map { PaperDeadline(it.optString("date"), it.optString("what")) },
            amount = if (o.isNull("amount") || !o.has("amount")) null else o.optDouble("amount").takeIf { !it.isNaN() },
            currency = o.optString("currency").ifEmpty { "EUR" },
            references = strings(o.optJSONArray("references")),
            summary = o.optString("summary"),
            action = o.optString("action").takeIf { it in ACTIONS } ?: "",
        )
    }

    fun draft(o: JSONObject): PaperDraft {
        val d = o.optJSONObject("draft") ?: o
        return PaperDraft(d.optString("id"), d.optString("created"), d.optString("origin"), fields(d.optJSONObject("fields")))
    }

    fun scanResult(o: JSONObject): PaperScanResult =
        PaperScanResult(draft(o), o.optString("auto"), o.optJSONObject("letter")?.let { letter(it) })

    fun drafts(o: JSONObject): List<PaperDraft> {
        val a = o.optJSONArray("drafts") ?: JSONArray()
        return (0 until a.length()).mapNotNull { a.optJSONObject(it) }.map { draft(it) }
    }

    fun letter(o: JSONObject): PaperLetter =
        PaperLetter(o.optInt("id"), o.optString("path"), o.optBoolean("action_done"), fields(o.optJSONObject("fields")))

    fun letters(o: JSONObject): List<PaperLetter> {
        val a = o.optJSONArray("letters") ?: JSONArray()
        return (0 until a.length()).mapNotNull { a.optJSONObject(it) }.map { letter(it) }
    }

    fun deadlines(o: JSONObject): List<PaperDeadlineItem> {
        val a = o.optJSONArray("deadlines") ?: JSONArray()
        return (0 until a.length()).mapNotNull { a.optJSONObject(it) }.map {
            PaperDeadlineItem(
                it.optString("date"), it.optString("what"),
                if (it.isNull("days_left")) null else it.optInt("days_left"),
                letter(it.optJSONObject("letter") ?: JSONObject()),
            )
        }
    }

    fun fieldsJson(f: PaperFields): JSONObject = JSONObject()
        .put("sender", f.sender.trim())
        .put("type", f.type)
        .put("date", f.date.trim())
        .put("deadlines", JSONArray().apply { f.deadlines.forEach { put(JSONObject().put("date", it.date).put("what", it.what)) } })
        .put("amount", f.amount ?: JSONObject.NULL)
        .put("currency", f.currency)
        .put("references", JSONArray(f.references))
        .put("summary", f.summary.trim())
        .put("action", f.action)

    // ---- the review form edits deadlines, amount and references as text ----------------------------------

    /** One deadline per line: "2026-12-18 pay invoice". */
    fun deadlinesText(list: List<PaperDeadline>) = list.joinToString("\n") { "${it.date} ${it.what}".trim() }

    /** Lines starting with an ISO date (or DD.MM.YYYY) become deadlines; other lines are ignored. */
    fun parseDeadlines(text: String): List<PaperDeadline> = text.lines().mapNotNull { raw ->
        val line = raw.trim()
        val iso = ISO.find(line)?.takeIf { it.range.first == 0 }?.value
            ?: Regex("""^(\d{1,2})\.(\d{1,2})\.(\d{4})""").find(line)?.let { m ->
                val (d, mo, y) = m.destructured
                "%s-%02d-%02d".format(y, mo.toInt(), d.toInt())
            }
        iso?.let { PaperDeadline(it, line.substringAfter(' ', "").trim().ifEmpty { "due" }) }
    }

    /** "49,90" / "1.234,56" / "49.90" -> 49.9; blank or unreadable -> null. */
    fun parseAmount(text: String): Double? {
        var s = text.replace(Regex("""[^\d.,]"""), "")
        if (s.isEmpty()) return null
        s = when {
            s.contains(',') && s.contains('.') -> if (s.lastIndexOf(',') > s.lastIndexOf('.')) s.replace(".", "").replace(',', '.') else s.replace(",", "")
            s.contains(',') -> s.replace(',', '.')
            else -> s
        }
        return s.toDoubleOrNull()
    }

    fun amountText(v: Double?) = v?.let { "%.2f".format(java.util.Locale.ROOT, it) }.orEmpty()

    fun parseRefs(text: String) = text.split(',', '\n').map { it.trim() }.filter { it.isNotEmpty() }

    /** "2026-12-18" -> ok; "" is allowed (unknown date). */
    fun validDate(s: String) = s.isBlank() || ISO.matches(s.trim())

    /** The library file name the server will use (`<date> <sender> <type>.pdf`), shown under the form. */
    fun fileName(f: PaperFields, today: String): String {
        val sender = f.sender.replace(Regex("""[^\p{L}\p{N} &.\-]+"""), " ").trim().replace(Regex("""\s+"""), " ").ifEmpty { "Unknown" }
        val day = f.date.ifBlank { today }
        return "paperwork/${f.type}/${day.take(4)}/$day $sender ${f.type}.pdf"
    }
}

package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate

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

    private val MONTHS: Map<String, Int> = listOf(
        "jan januar january jänner", "feb februar february", "mär märz mrz maerz mar march", "apr april", "mai may", "jun juni june",
        "jul juli july", "aug august", "sep sept september", "okt oktober oct october", "nov november", "dez dezember dec december",
    ).flatMapIndexed { i, names -> names.split(' ').map { it to i + 1 } }.toMap()

    private const val END = """(?![\p{L}\d])"""
    private val LEAD = Regex("""^(?:[-•*–]\s*)?(?:(?:bis|by|am|on|until|due|fällig|zum|spätestens)\s+)*""", RegexOption.IGNORE_CASE)
    private val YMD = Regex("""^(\d{4})-(\d{1,2})-(\d{1,2})$END""")

    /** 15.1.2027, 15.01.27, 15.1., 15.01 (a month without its dot needs two digits, "1.5" is a number). */
    private val DOTS = Regex("""^(\d{1,2})\.\s?(?:(\d{1,2})\.(?:\s?(\d{4})|(\d{2}))?|(\d{2}))$END""")
    private val SLASHES = Regex("""^(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})$END""")
    private val DAY_MONTH = Regex("""^(\d{1,2})(?:\.|st|nd|rd|th)?\s*(\p{L}{3,9})\.?(?:,?\s+(\d{4}))?$END""")
    private val MONTH_DAY = Regex("""^(\p{L}{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?$END""")

    /** The day, or null when it does not exist. Without a [year]: the next such day from [from] on. */
    private fun day(year: String, month: Int, day: Int, from: LocalDate): LocalDate? {
        fun at(y: Int) = runCatching { LocalDate.of(y, month, day) }.getOrNull()
        if (year.isNotEmpty()) return at(year.toInt().let { if (it < 100) 2000 + it else it })
        return (0..8).firstNotNullOfOrNull { n -> at(from.year + n)?.takeIf { !it.isBefore(from) } }
    }

    /** One line of the deadlines field: [deadline] is null when no date could be read ([text] is kept). */
    data class DeadlineLine(val text: String, val deadline: PaperDeadline?)

    /**
     * Reads the deadlines field, one per line, the date first: 2026-12-18, 18.12.2026, 18.12.26, 18.12., 18.12, 18 Dec,
     * 18. Dezember, December 18. Without a year it is the next such day after the letter's date (else after [today]).
     */
    fun readDeadlines(text: String, letterDate: String, today: LocalDate): List<DeadlineLine> {
        val from = runCatching { LocalDate.parse(letterDate.trim()) }.getOrNull() ?: today
        return text.lines().map { it.trim() }.filter { it.isNotEmpty() }.map { line ->
            val rest = line.substring(LEAD.find(line)?.value?.length ?: 0)
            var used = 0
            fun hit(r: Regex, read: (List<String>) -> LocalDate?): LocalDate? =
                r.find(rest)?.let { m -> read(m.groupValues)?.also { used = m.value.length } }
            val date = hit(YMD) { (_, y, m, d) -> day(y, m.toInt(), d.toInt(), from) }
                ?: hit(DOTS) { g -> day(g[3] + g[4], (g[2] + g[5]).toInt(), g[1].toInt(), from) }
                ?: hit(SLASHES) { (_, d, m, y) -> day(y, m.toInt(), d.toInt(), from) }
                ?: hit(DAY_MONTH) { (_, d, m, y) -> MONTHS[m.lowercase()]?.let { day(y, it, d.toInt(), from) } }
                ?: hit(MONTH_DAY) { (_, m, d, y) -> MONTHS[m.lowercase()]?.let { day(y, it, d.toInt(), from) } }
            val what = rest.substring(used).trim(' ', ':', ',', '-', '–', '\t').ifEmpty { "due" }
            DeadlineLine(line, date?.let { PaperDeadline(it.toString(), what) })
        }
    }

    /** The server keeps this many characters of a summary. */
    const val SUMMARY_MAX = 400

    /** The summary with the lines that have no date added as notes: what was typed is not lost, a long summary makes room. */
    fun summaryWithNotes(summary: String, lines: List<DeadlineLine>): String {
        val notes = lines.filter { it.deadline == null }.joinToString(" · ") { it.text }
        if (notes.isEmpty()) return summary
        val head = summary.trim().take((SUMMARY_MAX - notes.length - 3).coerceAtLeast(0)).trim()
        return if (head.isEmpty()) notes else "$head · $notes"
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

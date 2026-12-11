package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.NumberFormat
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.format.TextStyle
import java.util.Locale
import kotlin.math.abs

data class MoneyMember(val key: String, val name: String, val cents: Long)

/** `GET /money/summary` reduced to what the header card needs. */
data class MoneySummary(
    val me: String,
    val currency: String,
    val youCents: Long,
    val members: List<MoneyMember>,
    /** Expenses booked since the last settle-up. */
    val sinceSettle: Int = 0,
) {
    val meKey: String get() = members.firstOrNull { it.key == me || it.name == me }?.key ?: me

    /** The other member of the group (the settle counterpart), if any. */
    val partner: MoneyMember? get() = members.firstOrNull { it.key != me && it.name != me }
}

/** One row of `/money/query` or `/money/top`; [allocations] only after [MoneyParse.entryAllocations]. */
data class MoneyRow(
    val id: String,
    val date: String,
    val description: String,
    val category: String,
    val type: String,
    val payer: String,
    val payerName: String,
    val cents: Long,
    val currency: String,
    /** Shown from the local outbox, not yet confirmed by the server. */
    val pending: Boolean = false,
)

/** A receipt file of an expense (kept in the storage shared by both partners). */
data class MoneyReceipt(val name: String, val mime: String)

data class MoneyReceipts(val files: List<MoneyReceipt> = emptyList(), val missing: Int = 0)

/** Adding a receipt file to an expense (`POST /money/entries/{id}/receipts?name=`, raw body). */
object ReceiptUpload {
    const val MAX_BYTES = 25 * 1024 * 1024

    private val EXT = mapOf("image/jpeg" to "jpg", "image/png" to "png", "image/webp" to "webp", "image/heic" to "heic", "application/pdf" to "pdf", "text/plain" to "txt")

    /** A file name for the picked/captured file: its own name when it has one, else `receipt-<time>.<ext by mime>`. */
    fun fileName(display: String?, mime: String?, now: Long): String {
        val clean = display?.substringAfterLast('/')?.trim().orEmpty()
        if (clean.isNotEmpty()) return clean
        return "receipt-$now." + (EXT[mime?.lowercase()] ?: "jpg")
    }

    /** Request path (the server keeps only a safe form of the name). */
    fun path(entryId: String, name: String): String =
        "/money/entries/" + java.net.URLEncoder.encode(entryId, "UTF-8") + "/receipts?name=" + java.net.URLEncoder.encode(name, "UTF-8").replace("+", "%20")

    fun tooBig(size: Long) = size > MAX_BYTES

    /** The `{ok, entry}` answer -> the entry's receipts (what the detail sheet shows after the upload). */
    fun result(o: JSONObject): MoneyReceipts {
        val e = o.optJSONObject("entry") ?: return MoneyReceipts()
        val files = e.optJSONArray("receipts")?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it) } }.orEmpty()
            .map { MoneyReceipt(it.optString("name"), it.optString("mime")) }
        return MoneyReceipts(files, e.optInt("receipts_missing"))
    }
}

data class MoneyPage(val rows: List<MoneyRow>, val total: Long, val count: Int, val more: Boolean)

/** One `/money/breakdown` bucket. */
data class MoneyBucket(val key: String, val sumCents: Long, val count: Int)

data class MoneyPerson(val member: String, val paid: Long, val consumed: Long, val net: Long)

data class MoneyRecurring(val key: String, val count: Int, val avgCents: Long, val cadence: String)

object MoneyParse {
    private fun JSONArray.objs(): List<JSONObject> = (0 until length()).mapNotNull { optJSONObject(it) }

    fun summary(o: JSONObject): MoneySummary {
        val b = o.optJSONArray("balances")?.objs()?.firstOrNull()
        val members = b?.optJSONArray("members")?.objs().orEmpty()
            .map { MoneyMember(it.optString("key"), it.optString("name").ifBlank { it.optString("key") }, it.optLong("cents")) }
        return MoneySummary(
            o.optString("me"),
            b?.optString("currency").orEmpty().ifBlank { o.optJSONObject("group")?.optString("currency").orEmpty().ifBlank { "EUR" } },
            b?.optLong("you_cents") ?: 0L,
            members,
            o.optJSONObject("since_settle")?.optInt("count") ?: 0,
        )
    }

    fun row(o: JSONObject) = MoneyRow(
        o.optString("id"), o.optString("date"), o.optString("description"), o.optString("category").ifBlank { "other" },
        o.optString("type", "expense"), o.optString("payer"), o.optString("payer_name").ifBlank { o.optString("payer") },
        o.optLong("amount_cents"), o.optString("currency", "EUR"),
    )

    fun page(o: JSONObject): MoneyPage {
        val rows = o.optJSONArray("rows")?.objs().orEmpty().map(::row)
        val total = o.optJSONArray("totals")?.objs()?.firstOrNull()?.optLong("cents") ?: rows.sumOf { it.cents }
        return MoneyPage(rows, total, o.optInt("total", rows.size), o.optBoolean("more"))
    }

    fun buckets(o: JSONObject): List<MoneyBucket> =
        o.optJSONArray("rows")?.objs().orEmpty().map { MoneyBucket(it.optString("key"), it.optLong("sum_cents"), it.optInt("count")) }

    fun persons(o: JSONObject): List<MoneyPerson> =
        o.optJSONArray("persons")?.objs().orEmpty()
            .map { MoneyPerson(it.optString("member"), it.optLong("paid_cents"), it.optLong("consumed_cents"), it.optLong("net_cents")) }

    fun recurring(o: JSONObject): List<MoneyRecurring> =
        o.optJSONArray("recurring")?.objs().orEmpty()
            .map { MoneyRecurring(it.optString("key"), it.optInt("count"), it.optLong("avg_cents"), it.optString("cadence")) }

    /** Receipt files of entry [id] in a `/money/entries` response, plus how many are missing from the shared storage. */
    fun entryReceipts(o: JSONObject, id: String): MoneyReceipts {
        val e = o.optJSONArray("entries")?.objs()?.firstOrNull { it.optString("id") == id } ?: return MoneyReceipts()
        val files = e.optJSONArray("receipts")?.objs().orEmpty().map { MoneyReceipt(it.optString("name"), it.optString("mime")) }
        return MoneyReceipts(files, e.optInt("receipts_missing"))
    }

    /** Allocations (member → cents) of entry [id] in a `/money/entries` response, or null. */
    fun entryAllocations(o: JSONObject, id: String): Map<String, Long>? {
        val e = o.optJSONArray("entries")?.objs()?.firstOrNull { it.optString("id") == id } ?: return null
        val a = e.optJSONObject("allocations") ?: return null
        return a.keys().asSequence().associateWith { a.optLong(it) }
    }
}

object MoneyFormat {
    private fun nf() = NumberFormat.getInstance(Locale.GERMANY).apply { minimumFractionDigits = 2; maximumFractionDigits = 2 }

    /** `102676` → "1.026,76 €" (de-DE, other currencies by code). */
    fun cents(c: Long, currency: String = "EUR"): String {
        val sym = if (currency == "EUR" || currency.isBlank()) "€" else currency
        return (if (c < 0) "-" else "") + nf().format(abs(c) / 100.0) + " " + sym
    }

    /** Header sentence for the balance in plain words. */
    fun balance(youCents: Long, partner: String, currency: String): String = when {
        youCents == 0L -> "All settled"
        youCents < 0 -> "You owe $partner ${cents(-youCents, currency)}"
        else -> "$partner owes you ${cents(youCents, currency)}"
    }

    /** "2026-12-03" → "03.12.2026"; "2026-12" → "Dec 2026"-style short label via [monthShort]. */
    fun date(iso: String): String = iso.split("-").let { if (it.size == 3) "${it[2]}.${it[1]}.${it[0]}" else iso }

    private val MONTHS = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    fun monthShort(ym: String): String = ym.split("-").let { p -> p.getOrNull(1)?.toIntOrNull()?.let { MONTHS.getOrNull(it - 1) } ?: ym }

    fun category(c: String): String = c.replace('_', ' ').replaceFirstChar { it.uppercase() }
}

/** Server category names the form offers ("Auto" lets the server pick from the description). */
val MONEY_CATEGORIES = listOf("groceries", "restaurant", "home", "transport", "trip", "gifts", "health", "fun", "going_out", "shopping", "other")

object MoneyLook {
    fun emoji(category: String): String = when (category.lowercase()) {
        "groceries" -> "\uD83D\uDED2"
        "restaurant" -> "\uD83C\uDF7D\uFE0F"
        "home" -> "\uD83C\uDFE0"
        "transport" -> "\uD83D\uDE8C"
        "trip" -> "\u2708\uFE0F"
        "gifts" -> "\uD83C\uDF81"
        "health" -> "\uD83D\uDC8A"
        "fun" -> "\uD83C\uDFAC"
        "going_out" -> "\uD83C\uDF78"
        "shopping" -> "\uD83D\uDECD\uFE0F"
        "income" -> "\uD83D\uDCB6"
        "settle", "transfer" -> "\uD83E\uDD1D"
        else -> "\uD83E\uDDFE"
    }

    /** "Today", "Yesterday", else "Mon 8 Dec" (adds the year when it is not this one). */
    fun dayHeader(iso: String, today: LocalDate = LocalDate.now()): String {
        val d = runCatching { LocalDate.parse(iso) }.getOrNull() ?: return iso
        return when (d) {
            today -> "Today"
            today.minusDays(1) -> "Yesterday"
            else -> "${d.dayOfWeek.getDisplayName(TextStyle.SHORT, Locale.ENGLISH)} ${d.dayOfMonth} ${MoneyFormat.monthShort(d.toString().take(7))}" +
                if (d.year != today.year) " ${d.year}" else ""
        }
    }

    fun initial(name: String): String = name.trim().take(1).uppercase()
}

/** One change waiting to be sent: [kind] is add | patch | delete | undo; [body] is the request body (add/patch). */
data class MoneyOp(val id: String, val kind: String, val entryId: String, val body: JSONObject, val ts: Long)

/** Small persistent queue (JSON file) of money writes made while offline or not yet confirmed. */
class MoneyOutbox(private val file: File) {
    private var ops: MutableList<MoneyOp>? = null

    @Synchronized
    fun all(): List<MoneyOp> = load().toList()

    @Synchronized
    fun add(op: MoneyOp) { load().add(op); save() }

    @Synchronized
    fun remove(id: String) { if (load().removeAll { it.id == id }) save() }

    /** Replace the op with the same id (used to fold an edit into a still-pending add). */
    @Synchronized
    fun replace(op: MoneyOp) { val l = load(); val i = l.indexOfFirst { it.id == op.id }; if (i >= 0) { l[i] = op; save() } }

    @Synchronized
    fun removeEntry(entryId: String) { if (load().removeAll { it.entryId == entryId }) save() }

    @Synchronized
    fun clear() { load().clear(); save() }

    private fun load(): MutableList<MoneyOp> = ops ?: run {
        val l = mutableListOf<MoneyOp>()
        runCatching {
            if (file.exists()) {
                val a = JSONArray(file.readText())
                for (i in 0 until a.length()) {
                    val o = a.getJSONObject(i)
                    l += MoneyOp(o.getString("id"), o.getString("kind"), o.getString("entry"), o.optJSONObject("body") ?: JSONObject(), o.optLong("ts"))
                }
            }
        }
        ops = l
        l
    }

    private fun save() {
        val a = JSONArray()
        load().forEach { a.put(JSONObject().put("id", it.id).put("kind", it.kind).put("entry", it.entryId).put("body", it.body).put("ts", it.ts)) }
        runCatching {
            val tmp = File(file.path + ".tmp")
            tmp.writeText(a.toString())
            if (!tmp.renameTo(file)) { file.writeText(a.toString()); tmp.delete() }
        }
    }
}

/** The server list with the outbox laid over it: pending adds on top, pending edits applied, pending deletes hidden. */
object MoneyOverlay {
    fun apply(rows: List<MoneyRow>, ops: List<MoneyOp>, names: Map<String, String>, currency: String): Pair<List<MoneyRow>, Long> {
        var out = rows
        var delta = 0L
        for (op in ops) when (op.kind) {
            "add" -> if (out.none { it.id == op.entryId }) {
                val b = op.body
                val cents = b.optLong("amount_cents")
                val payer = b.optString("payer")
                out = listOf(MoneyRow(op.entryId, b.optString("date"), b.optString("description"), b.optString("category").ifBlank { "other" }, "expense", payer, names[payer] ?: payer, cents, currency, pending = true)) + out
                delta += cents
            }
            "patch" -> out = out.map { r ->
                if (r.id != op.entryId) r else {
                    val b = op.body
                    val c = if (b.has("amount_cents")) b.optLong("amount_cents") else r.cents
                    delta += c - r.cents
                    val payer = if (b.has("payer")) b.optString("payer") else r.payer
                    r.copy(
                        description = if (b.has("description")) b.optString("description") else r.description,
                        date = if (b.has("date")) b.optString("date") else r.date,
                        category = if (b.has("category")) b.optString("category") else r.category,
                        payer = payer, payerName = names[payer] ?: r.payerName, cents = c, pending = true,
                    )
                }
            }
            "delete" -> {
                out.firstOrNull { it.id == op.entryId }?.let { delta -= it.cents }
                out = out.filter { it.id != op.entryId }
            }
        }
        return out to delta
    }
}

/** Date helpers of the expense form (unit-tested): the picker works in UTC millis of the chosen day. */
object MoneyDates {
    fun today(now: java.time.LocalDate = java.time.LocalDate.now()) = now.toString()
    fun yesterday(now: java.time.LocalDate = java.time.LocalDate.now()) = now.minusDays(1).toString()

    /** "yyyy-MM-dd" -> picker millis (UTC midnight), null when unparsable. */
    fun toPickerMillis(date: String): Long? =
        runCatching { java.time.LocalDate.parse(date).toEpochDay() * 86_400_000L }.getOrNull()

    /** Picker millis (UTC midnight) -> "yyyy-MM-dTdd". */
    fun fromPickerMillis(ms: Long): String = java.time.LocalDate.ofEpochDay(Math.floorDiv(ms, 86_400_000L)).toString()
}

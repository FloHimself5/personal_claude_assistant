package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.text.NumberFormat
import java.util.Locale
import kotlin.math.abs

data class MoneyMember(val key: String, val name: String, val cents: Long)

/** `GET /money/summary` reduced to what the header card needs. */
data class MoneySummary(val me: String, val currency: String, val youCents: Long, val members: List<MoneyMember>) {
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
)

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

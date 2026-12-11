package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** One subscription or contract (`/contracts`, `features.contracts`); `end`/`noticeBy` are computed by the server. */
data class ContractItem(
    val id: Int,
    val name: String,
    val provider: String,
    val category: String,
    val amountCents: Long,
    val currency: String,
    val interval: String,
    val start: String,
    val minTerm: String,
    val notice: String,
    val endOfMonth: Boolean,
    val renewal: String,
    val source: String,
    val doc: String,
    val note: String,
    val cancelledFor: String,
    val monthlyCents: Long,
    val yearlyCents: Long,
    val end: String?,
    val noticeBy: String?,
    val daysLeft: Int?,
    val ended: Boolean,
    /** keep | cancel | unused: cancel / unused make Jarvis offer a cancellation letter before the notice deadline. */
    val intent: String = "keep",
    /** The shared document of the contract (`GET /contracts/{id}/doc`), or null. */
    val docFile: ContractDoc? = null,
)

data class ContractDoc(val name: String, val mime: String)

/** A candidate from recurring expenses or a contract letter; added only when the user confirms. */
data class ContractSuggestion(
    val key: String,
    val source: String,
    val text: String,
    val name: String,
    val category: String,
    val amountCents: Long,
    val currency: String,
    val interval: String,
)

data class ContractTotal(val currency: String, val monthlyCents: Long, val yearlyCents: Long, val byCategory: List<Pair<String, Long>>)

data class ContractsData(val items: List<ContractItem>, val totals: List<ContractTotal>, val suggestions: List<ContractSuggestion>)

val CONTRACT_CATEGORIES = listOf("streaming", "phone", "internet", "insurance", "gym", "energy", "software", "news", "music", "transport", "storage", "other")
val CONTRACT_INTERVALS = listOf("weekly", "monthly", "quarterly", "yearly")
val CONTRACT_RENEWALS = listOf("none", "monthly", "yearly")

object ContractsLogic {
    private fun JSONArray.objs(): List<JSONObject> = (0 until length()).mapNotNull { optJSONObject(it) }

    val INTENTS = listOf("keep", "cancel", "unused")

    private fun JSONObject.str(key: String): String? = if (isNull(key)) null else optString(key).ifBlank { null }

    fun item(o: JSONObject) = ContractItem(
        o.optInt("id"), o.optString("name"), o.optString("provider"), o.optString("category", "other"),
        o.optLong("amount_cents"), o.optString("currency", "EUR"), o.optString("interval", "monthly"),
        o.optString("start"), o.optString("min_term"), o.optString("notice"), o.optBoolean("end_of_month"),
        o.optString("renewal", "monthly"), o.optString("source", "manual"), o.optString("doc"), o.optString("note"),
        o.optString("cancelled_for"), o.optLong("monthly_cents"), o.optLong("yearly_cents"),
        o.str("end"), o.str("notice_by"), if (o.isNull("days_left")) null else o.optInt("days_left"), o.optBoolean("ended"),
        o.optString("intent").takeIf { it in INTENTS } ?: "keep",
        o.optJSONObject("doc_file")?.let { ContractDoc(it.optString("name"), it.optString("mime")) },
    )

    fun suggestion(o: JSONObject) = ContractSuggestion(
        o.optString("key"), o.optString("source"), o.optString("text"), o.optString("name"),
        o.optString("category", "other"), o.optLong("amount_cents"), o.optString("currency", "EUR"), o.optString("interval", "monthly"),
    )

    fun parse(o: JSONObject): ContractsData = ContractsData(
        o.optJSONArray("contracts")?.objs().orEmpty().map(::item),
        o.optJSONArray("totals")?.objs().orEmpty().map { t ->
            ContractTotal(
                t.optString("currency", "EUR"), t.optLong("monthly_cents"), t.optLong("yearly_cents"),
                t.optJSONArray("by_category")?.objs().orEmpty().map { it.optString("category") to it.optLong("monthly_cents") },
            )
        },
        o.optJSONArray("suggestions")?.objs().orEmpty().map(::suggestion),
    )

    /** "13,99" / "13.99" to cents; null when it is not a number of zero or more. */
    fun cents(text: String): Long? = text.trim().replace(',', '.').toBigDecimalOrNull()?.takeIf { it.signum() >= 0 }?.movePointRight(2)?.toLong()

    /** The form's request body; blank optional fields are sent empty so an edit can clear them. */
    fun body(
        name: String, provider: String, category: String, cents: Long, interval: String, start: String,
        minTerm: String, notice: String, endOfMonth: Boolean, renewal: String, intent: String = "keep",
    ): JSONObject = JSONObject()
        .put("name", name.trim()).put("provider", provider.trim()).put("category", category)
        .put("amount_cents", cents).put("interval", interval).put("start", start.trim())
        .put("min_term", minTerm.trim()).put("notice", notice.trim()).put("end_of_month", endOfMonth)
        .put("renewal", renewal).put("intent", intent)

    /** The contract whose notice deadline is next (still open, not cancelled), or null. */
    fun nextNotice(items: List<ContractItem>): ContractItem? =
        items.filter { it.noticeBy != null && it.cancelledFor.isBlank() }.minByOrNull { it.noticeBy!! }

    /** A valid ISO date, or blank (allowed for the optional start). */
    fun dateOk(text: String): Boolean = text.isBlank() || runCatching { java.time.LocalDate.parse(text.trim()) }.isSuccess
}

package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.MoneyBucket
import io.github.jarvis.companion.data.MoneyParse
import io.github.jarvis.companion.data.MoneyPerson
import io.github.jarvis.companion.data.MoneyRecurring
import io.github.jarvis.companion.data.MoneyRow
import io.github.jarvis.companion.data.MoneySummary
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.time.LocalDate
import java.time.YearMonth
import java.util.UUID

enum class MoneyPeriod(val label: String, val param: String?) {
    THIS_MONTH("This month", "this month"),
    LAST_MONTH("Last month", "last month"),
    THIS_YEAR("This year", "this year"),
    ALL("All", null),
}

enum class MoneySort(val label: String, val param: String) { DATE("Date", "date"), AMOUNT("Amount", "amount"), CATEGORY("Category", "category") }

data class MoneyUi(
    val summary: MoneySummary? = null,
    val rows: List<MoneyRow> = emptyList(),
    val total: Long = 0,
    val count: Int = 0,
    val more: Boolean = false,
    val sort: MoneySort = MoneySort.DATE,
    val query: String = "",
    val category: String? = null,
    val period: MoneyPeriod = MoneyPeriod.THIS_MONTH,
    /** `YYYY-MM` picked from the monthly chart; overrides [period]. */
    val month: String? = null,
    val categories: List<MoneyBucket> = emptyList(),
    val months: List<MoneyBucket> = emptyList(),
    val top: List<MoneyRow> = emptyList(),
    val persons: List<MoneyPerson> = emptyList(),
    val recurring: List<MoneyRecurring> = emptyList(),
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val loadingMore: Boolean = false,
    val error: String? = null,
    val notice: String? = null,
    val sending: Boolean = false,
    val detail: MoneyRow? = null,
    val detailSplit: Map<String, Long>? = null,
)

/** Money tab state (`/money/...`, `features.expenses`): header balance, entry list with filters, analysis. */
class MoneyController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val onError: (Exception) -> Unit,
) {
    private val _state = MutableStateFlow(MoneyUi())
    val state: StateFlow<MoneyUi> = _state
    private var listJob: kotlinx.coroutines.Job? = null

    private fun scopeParams(u: MoneyUi): Map<String, String> = buildMap {
        val m = u.month
        if (m != null) {
            val ym = YearMonth.parse(m)
            put("since", ym.atDay(1).toString())
            put("until", ym.atEndOfMonth().toString())
        } else u.period.param?.let { put("period", it) }
    }

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                val s = async { a.moneySummary() }
                val an = async { loadAnalysis(a, _state.value) }
                val page = async { a.moneyGet("query", listParams(_state.value, 0)) }
                val summary = s.await()
                val analysis = an.await()
                val p = MoneyParse.page(page.await())
                _state.update {
                    analysis(it.copy(summary = summary, rows = p.rows, total = p.total, count = p.count, more = p.more, loaded = true, loading = false, error = null))
                }
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = e.message ?: "$e") }
            }
        }
    }

    private fun listParams(u: MoneyUi, offset: Int): Map<String, String> = scopeParams(u) + buildMap {
        put("sort", u.sort.param)
        put("order", if (u.sort == MoneySort.CATEGORY) "asc" else "desc")
        put("limit", "50")
        put("offset", offset.toString())
        if (u.query.isNotBlank()) put("q", u.query.trim())
        u.category?.let { put("category", it) }
    }

    private suspend fun loadAnalysis(a: Api, u: MoneyUi): (MoneyUi) -> MoneyUi = kotlinx.coroutines.coroutineScope {
        val sp = scopeParams(u)
        val since = LocalDate.now().withDayOfMonth(1).minusMonths(11).toString()
        val cats = async { MoneyParse.buckets(a.moneyGet("breakdown", sp + ("by" to "category"))) }
        val months = async { MoneyParse.buckets(a.moneyGet("breakdown", mapOf("by" to "month", "since" to since))) }
        val top = async { MoneyParse.page(a.moneyGet("top", sp + ("n" to "10"))).rows }
        val persons = async { MoneyParse.persons(a.moneyGet("breakdown", sp + ("persons" to "1"))) }
        val rec = async { MoneyParse.recurring(a.moneyGet("breakdown", sp + mapOf("recurring" to "1", "min_count" to "3"))) }
        val c = cats.await()
        val m = months.await()
        val t = top.await()
        val p = persons.await()
        val r = rec.await()
        val f: (MoneyUi) -> MoneyUi = { s -> s.copy(categories = c.sortedByDescending { it.sumCents }, months = m, top = t, persons = p, recurring = r) }
        f
    }

    /** Re-run the list and the analysis after a filter changed. */
    private fun reload(change: (MoneyUi) -> MoneyUi) {
        _state.update(change)
        listJob?.cancel()
        listJob = scope.launch { runList(); }
        refreshAnalysis()
    }

    private fun refreshAnalysis() {
        val a = api() ?: return
        scope.launch {
            try {
                val f = loadAnalysis(a, _state.value)
                _state.update(f)
            } catch (e: Exception) {
                _state.update { it.copy(error = e.message ?: "$e") }
            }
        }
    }

    private suspend fun runList() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        try {
            val p = MoneyParse.page(a.moneyGet("query", listParams(_state.value, 0)))
            _state.update { it.copy(rows = p.rows, total = p.total, count = p.count, more = p.more, loading = false, error = null) }
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(loading = false, error = e.message ?: "$e") }
        }
    }

    fun loadMore() {
        val a = api() ?: return
        val u = _state.value
        if (!u.more || u.loadingMore || u.loading) return
        _state.update { it.copy(loadingMore = true) }
        scope.launch {
            try {
                val p = MoneyParse.page(a.moneyGet("query", listParams(u, u.rows.size)))
                _state.update { it.copy(rows = it.rows + p.rows, more = p.more, loadingMore = false) }
            } catch (e: Exception) {
                _state.update { it.copy(loadingMore = false, error = e.message ?: "$e") }
            }
        }
    }

    fun setSort(s: MoneySort) = reload { it.copy(sort = s) }
    fun setQuery(q: String) = reload { it.copy(query = q) }
    fun setCategory(c: String?) = reload { it.copy(category = c) }
    fun setPeriod(p: MoneyPeriod) = reload { it.copy(period = p, month = null) }
    fun setMonth(m: String?) = reload { it.copy(month = m) }

    fun clear() = _state.update { MoneyUi() }
    fun dismissNotice() = _state.update { it.copy(notice = null, error = null) }

    fun showDetail(r: MoneyRow?) {
        _state.update { it.copy(detail = r, detailSplit = null) }
        val a = api() ?: return
        if (r == null) return
        scope.launch {
            try {
                val next = LocalDate.parse(r.date).plusDays(1).toString()
                val alloc = MoneyParse.entryAllocations(a.moneyEntries(next), r.id)
                _state.update { if (it.detail?.id == r.id) it.copy(detailSplit = alloc) else it }
            } catch (_: Exception) {
            }
        }
    }

    /** Record an expense; [split] is the server split spec. Reports failures in the sheet (no offline queue here). */
    fun add(description: String, amountCents: Long, date: String, payer: String, split: JSONObject?, done: () -> Unit) {
        val a = api() ?: return
        _state.update { it.copy(sending = true, error = null) }
        scope.launch {
            try {
                val body = JSONObject().put("uuid", UUID.randomUUID().toString()).put("description", description.trim())
                    .put("amount_cents", amountCents).put("date", date).put("payer", payer).put("source", "app")
                split?.let { body.put("split", it) }
                a.moneyAdd(body)
                _state.update { it.copy(sending = false, notice = "Added: ${description.trim()}") }
                done()
                refresh()
            } catch (e: Exception) {
                _state.update { it.copy(sending = false, error = e.message ?: "$e") }
            }
        }
    }

    fun settle() {
        val a = api() ?: return
        val s = _state.value.summary ?: return
        val partner = s.partner ?: return
        if (s.youCents == 0L) return
        _state.update { it.copy(sending = true, error = null) }
        scope.launch {
            try {
                // you owe -> you pay the partner; partner owes you -> partner pays you.
                val body = if (s.youCents < 0) JSONObject().put("to", partner.key) else JSONObject().put("to", s.me).put("from", partner.key)
                a.moneySettle(body)
                _state.update { it.copy(sending = false, notice = "Settled up") }
                refresh()
            } catch (e: Exception) {
                _state.update { it.copy(sending = false, error = e.message ?: "$e") }
            }
        }
    }
}

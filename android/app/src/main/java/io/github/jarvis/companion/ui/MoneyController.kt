package io.github.jarvis.companion.ui

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.data.MoneyOp
import io.github.jarvis.companion.data.MoneyOutbox
import io.github.jarvis.companion.data.MoneyOverlay
import io.github.jarvis.companion.data.MoneyBucket
import io.github.jarvis.companion.data.MoneyParse
import io.github.jarvis.companion.data.MoneyPerson
import io.github.jarvis.companion.data.MoneyRecurring
import io.github.jarvis.companion.data.MoneyReceipts
import io.github.jarvis.companion.data.ReceiptUpload
import io.github.jarvis.companion.data.MoneyRow
import io.github.jarvis.companion.data.MoneySummary
import io.github.jarvis.companion.data.OfflineLogic
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject
import java.time.LocalDate
import java.time.YearMonth
import java.util.UUID

/** The server's period phrase; the visible label comes from string resources (`labelRes()` in MoneyScreen). */
enum class MoneyPeriod(val param: String?) {
    THIS_MONTH("this month"),
    LAST_MONTH("last month"),
    THIS_YEAR("this year"),
    ALL(null),
}

data class MoneySnack(val message: String, val undoEntryId: String? = null, val nonce: Long = System.nanoTime())

enum class MoneySort(val param: String) { DATE("date"), AMOUNT("amount"), CATEGORY("category") }

data class MoneyUi(
    val summary: MoneySummary? = null,
    val rows: List<MoneyRow> = emptyList(),
    val total: Long = 0,
    val count: Int = 0,
    val more: Boolean = false,
    val sort: MoneySort = MoneySort.DATE,
    val query: String = "",
    val category: String? = null,
    /** Member key to filter by (paid by), or null. */
    val payer: String? = null,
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
    /** Short confirmation for a snackbar (optionally with Undo for [MoneySnack.undoEntryId]). */
    val snack: MoneySnack? = null,
    /** Changes not yet confirmed by the server (the outbox). */
    val pending: List<MoneyOp> = emptyList(),
    val sending: Boolean = false,
    val detail: MoneyRow? = null,
    val detailSplit: Map<String, Long>? = null,
    val detailReceipts: MoneyReceipts = MoneyReceipts(),
    /** A receipt file is being uploaded for the open expense. */
    val receiptBusy: Boolean = false,
)

/** Money tab state (`/money/...`, `features.expenses`): header balance, entry list with filters, analysis. */
class MoneyController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val outbox: MoneyOutbox,
    private val str: Strings,
) {
    private val _state = MutableStateFlow(MoneyUi(pending = outbox.all()))
    private val flushLock = Mutex()
    private var netCallback: ConnectivityManager.NetworkCallback? = null
    private var cm: ConnectivityManager? = null
    val state: StateFlow<MoneyUi> = _state

    /** Called after the outbox sent something (feeds the "last synced" time of the sync chip). */
    var onSynced: () -> Unit = {}

    /** The money outbox as a source of the shared sync chip (Retry sends now, Discard forgets the op). */
    val outboxSource: io.github.jarvis.companion.data.OutboxSource = object : io.github.jarvis.companion.data.OutboxSource {
        override val name = "money"
        override fun items() = outbox.all().map(io.github.jarvis.companion.data.OutboxLogic::fromMoney)
        override fun retry(id: String) = flush()
        override fun discard(id: String) { outbox.remove(id); publish() }
    }

    /** Friendly, localized text for a failed call; never the raw exception message. */
    private fun friendly(e: Exception): String = str.get(
        when {
            e is ApiException && e.code == 401 -> R.string.vm_unauth
            e is ApiException && e.code == 503 -> R.string.vm_starting
            e is ApiException && e.code == 429 -> R.string.vm_rate
            e is java.io.IOException && e !is ApiException -> R.string.mny_err_offline
            else -> R.string.mny_err_generic
        },
    )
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
                if (flushOps(a) > 0) _state.update { it.copy(pending = outbox.all()) }
                kotlinx.coroutines.coroutineScope { // a failing async child must throw into the catch below
                val s = async { a.moneySummary() }
                val an = async { loadAnalysis(a, _state.value) }
                val page = async { a.moneyGet("query", listParams(_state.value, 0)) }
                val summary = s.await()
                val analysis = an.await()
                val p = MoneyParse.page(page.await())
                _state.update {
                    analysis(it.copy(summary = summary, rows = p.rows, total = p.total, count = p.count, more = p.more, loaded = true, loading = false, error = null))
                }
                }
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = friendly(e)) }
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
        u.payer?.let { put("payer", it) }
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
                _state.update { it.copy(error = friendly(e)) }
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
            _state.update { it.copy(loading = false, error = friendly(e)) }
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
                _state.update { it.copy(loadingMore = false, error = friendly(e)) }
            }
        }
    }

    fun setSort(s: MoneySort) = reload { it.copy(sort = s) }
    fun setQuery(q: String) = reload { it.copy(query = q) }
    fun setCategory(c: String?) = reload { it.copy(category = c) }
    fun setPayer(p: String?) = reload { it.copy(payer = p) }
    fun resetFilters() = reload { it.copy(sort = MoneySort.DATE, category = null, payer = null, query = "") }
    fun setPeriod(p: MoneyPeriod) = reload { it.copy(period = p, month = null) }
    fun setMonth(m: String?) = reload { it.copy(month = m) }

    /** [keepOutbox]: what waits stays (unpaired, and it may be the same person who pairs again). */
    fun clear(keepOutbox: Boolean = false) {
        if (!keepOutbox) outbox.clear()
        _state.update { MoneyUi(pending = outbox.all()) }
    }
    fun dismissNotice() = _state.update { it.copy(error = null) }
    fun snackShown() = _state.update { it.copy(snack = null) }

    fun showDetail(r: MoneyRow?) {
        _state.update { it.copy(detail = r, detailSplit = null, detailReceipts = MoneyReceipts()) }
        val a = api() ?: return
        if (r == null) return
        scope.launch {
            try {
                val next = LocalDate.parse(r.date).plusDays(1).toString()
                val page = a.moneyEntries(next)
                val alloc = MoneyParse.entryAllocations(page, r.id)
                val rec = MoneyParse.entryReceipts(page, r.id)
                _state.update { if (it.detail?.id == r.id) it.copy(detailSplit = alloc, detailReceipts = rec) else it }
            } catch (_: Exception) {
            }
        }
    }

    /** Uploads [bytes] as a receipt of the open expense; the sheet then shows the shared list (both partners see it). */
    fun addReceipt(entryId: String, name: String, bytes: ByteArray, mime: String?) {
        val a = api() ?: return
        if (ReceiptUpload.tooBig(bytes.size.toLong())) return _state.update { it.copy(error = str.get(R.string.ui_money_receipt_too_big)) }
        _state.update { it.copy(receiptBusy = true) }
        scope.launch {
            try {
                val rec = ReceiptUpload.result(a.moneyReceiptUpload(entryId, name, bytes, mime))
                _state.update { s ->
                    s.copy(receiptBusy = false, snack = MoneySnack(str.get(R.string.ui_money_receipt_added)), detailReceipts = if (s.detail?.id == entryId) rec else s.detailReceipts)
                }
            } catch (e: Exception) {
                _state.update { it.copy(receiptBusy = false, error = (e as? ApiException)?.message ?: e.message ?: "$e") }
            }
        }
    }

    // --- Writes go through the outbox: shown at once, sent in order, retried until the server answers. ---

    private fun now() = System.currentTimeMillis()
    private fun publish() = _state.update { it.copy(pending = outbox.all()) }

    private fun enqueue(kind: String, entryId: String, body: JSONObject = JSONObject()) {
        outbox.add(MoneyOp(UUID.randomUUID().toString(), kind, entryId, body, now()))
        publish()
        flush()
    }

    /** Record an expense; [split] is the server split spec, [category] null = server decides. */
    fun add(description: String, amountCents: Long, date: String, payer: String, category: String?, split: JSONObject?, source: String = "app") {
        val id = UUID.randomUUID().toString()
        val body = JSONObject().put("uuid", id).put("description", description.trim()).put("amount_cents", amountCents)
            .put("date", date).put("payer", payer).put("source", source)
        category?.let { body.put("category", it) }
        split?.let { body.put("split", it) }
        _state.update { it.copy(snack = MoneySnack(str.get(R.string.ui_money_added, description.trim()))) }
        enqueue("add", id, body)
    }

    /** The kitchen's "Add 23,40 € groceries?": books the usual trip amount as the user's own expense (source "kitchen"). */
    fun addOffer(o: ExpenseOffer) {
        val me = _state.value.summary?.meKey ?: return
        add(MoneyFormat.category(o.category), o.cents, LocalDate.now().toString(), me, o.category, null, "kitchen")
    }

    /** Edit an entry: [changes] holds only the changed fields (description, amount_cents, date, category, payer, split). */
    fun edit(id: String, changes: JSONObject) {
        if (changes.length() == 0) return
        val pendingAdd = outbox.all().firstOrNull { it.kind == "add" && it.entryId == id }
        if (pendingAdd != null) { // not on the server yet: fold the edit into the queued add
            val b = JSONObject(pendingAdd.body.toString())
            changes.keys().forEach { k -> b.put(k, changes.get(k)) }
            outbox.replace(pendingAdd.copy(body = b))
            publish()
            flush()
        } else enqueue("patch", id, changes)
        _state.update { it.copy(snack = MoneySnack(str.get(R.string.ui_money_saved)), detail = null) }
    }

    fun delete(row: MoneyRow) {
        val pendingAdd = outbox.all().any { it.kind == "add" && it.entryId == row.id }
        if (pendingAdd) { // forget it, and tell the server in case it has it although the answer was lost (404 = it has not)
            outbox.removeEntry(row.id)
            enqueue("delete", row.id)
            _state.update { it.copy(snack = MoneySnack(str.get(R.string.ui_money_deleted)), detail = null) }
            return
        }
        _state.update { it.copy(snack = MoneySnack(str.get(R.string.ui_money_deleted_row, row.description), undoEntryId = row.id), detail = null) }
        enqueue("delete", row.id)
    }

    /** Undo of [delete]: cancel the queued delete, or ask the server to revert it. */
    fun undoDelete(id: String) {
        val queued = outbox.all().firstOrNull { it.kind == "delete" && it.entryId == id }
        if (queued != null) { outbox.remove(queued.id); publish(); return }
        enqueue("undo", id)
    }

    /** Send what is queued (app start, network back, after a write). Refreshes the lists when something went through. */
    fun flush() {
        val a = api() ?: return
        scope.launch {
            if (flushOps(a) > 0) { onSynced(); refresh() } else publish()
            retryLater()
        }
    }

    private var retry: kotlinx.coroutines.Job? = null
    private var tries = 0

    /** What the server could not take yet is tried again, less and less often. */
    private fun retryLater() {
        if (outbox.all().isEmpty()) { tries = 0; return }
        if (retry?.isActive == true) return
        retry = scope.launch {
            kotlinx.coroutines.delay(OfflineLogic.slowBackoffMs(tries++))
            retry = null
            flush()
        }
    }

    private suspend fun flushOps(a: Api): Int {
        if (!flushLock.tryLock()) return 0
        var sent = 0
        try {
            val stuck = mutableSetOf<String>() // entries the server trips over: their later steps wait with them, the others go on
            for (op in outbox.all()) {
                if (op.entryId in stuck) continue
                try {
                    when (op.kind) {
                        "add" -> a.moneyAdd(op.body)
                        "patch" -> a.moneyPatch(op.entryId, op.body)
                        "delete" -> a.moneyDelete(op.entryId)
                        "undo" -> a.moneyUndo(op.entryId)
                    }
                    outbox.remove(op.id)
                    sent++
                } catch (e: ApiException) {
                    val gone = e.code == 404 && op.kind == "delete"
                    when (OfflineLogic.verdict(e)) {
                        OfflineLogic.Verdict.REFUSED -> {
                            outbox.remove(op.id) // the server refuses it for good: drop and say so
                            if (gone) sent++ else _state.update { it.copy(error = str.get(R.string.mny_not_accepted)) }
                        }
                        OfflineLogic.Verdict.LATER -> stuck += op.entryId
                        else -> break
                    }
                } catch (e: java.io.IOException) {
                    break // offline: keep the rest queued
                }
            }
        } finally {
            flushLock.unlock()
        }
        publish()
        return sent
    }

    fun watchNetwork(ctx: Context) {
        val m = ctx.getSystemService(ConnectivityManager::class.java) ?: return
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) { flush() }
        }
        runCatching { m.registerDefaultNetworkCallback(cb); cm = m; netCallback = cb }
    }

    fun stopWatchingNetwork() {
        netCallback?.let { cb -> runCatching { cm?.unregisterNetworkCallback(cb) } }
        netCallback = null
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
                _state.update { it.copy(sending = false, snack = MoneySnack(str.get(R.string.ui_money_settled))) }
                refresh()
            } catch (e: Exception) {
                _state.update { it.copy(sending = false, error = friendly(e)) }
            }
        }
    }
}

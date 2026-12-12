package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.OutboxItem
import io.github.jarvis.companion.data.OutboxLogic
import io.github.jarvis.companion.data.OutboxSource
import io.github.jarvis.companion.data.QueuedOp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject

data class OfflineUi(
    val pending: List<QueuedOp> = emptyList(),
    /** Items older than 24 h waiting for the user's yes/no before they are sent. */
    val oldAsk: Int = 0,
)

/**
 * Things said or added while the server is unreachable (chat text, shopping adds, notes) are kept in [queue] and
 * sent in order when the connection is back, with backoff. Every item's id is the server's `client_id`, so a flush
 * that half-failed does not add anything twice. Approvals and calendar confirms are never queued.
 * Features add state uploads with [submit] (one entry per workout or list item, latest version wins) and send
 * them through a [Sender] registered for their kind; everything shares this one queue and its chip.
 */
class OfflineController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val queue: OfflineQueue,
    private val onChatSent: (Message) -> Unit,
    private val onSent: () -> Unit = {},
    private val now: () -> Long = System::currentTimeMillis,
) : OutboxSource {
    private val _state = MutableStateFlow(OfflineUi(pending = queue.all()))
    val state: StateFlow<OfflineUi> = _state
    private val lock = Mutex()
    private var retry: Job? = null
    private var failures = 0
    private var oldApproved = false

    private fun refreshState() {
        val all = queue.all()
        if (all.isEmpty()) oldApproved = false
        val old = if (oldApproved) 0 else OfflineLogic.old(all, now()).size
        _state.update { it.copy(pending = OfflineLogic.ordered(all), oldAsk = old) }
    }

    override val name = "offline"

    override fun items(): List<OutboxItem> = OfflineLogic.ordered(queue.all()).map { OutboxLogic.fromOp(it, name) }

    override fun retry(id: String) {
        queue.setFailed(id, false)
        refreshState()
        flush()
    }

    override fun discard(id: String) = drop(id)

    /** Unpair: drop the whole queue and stop retrying. */
    fun clear() {
        retry?.cancel()
        failures = 0
        queue.clear()
        refreshState()
    }

    /** Queued chat texts as local bubbles (shown with a clock until sent). */
    fun chatMessages(): List<Message> = queue.all().filter { it.kind == QueuedOp.CHAT }.map {
        Message("local:${it.id}", "user", it.text, it.ts / 1000.0, it.id, pending = true, queued = true)
    }

    fun enqueue(kind: String, text: String, id: String = OfflineLogic.newId()): QueuedOp {
        val op = QueuedOp(id, kind, text, now())
        queue.add(op)
        refreshState()
        scheduleRetry()
        return op
    }

    /** How a feature sends its own kind of op (workouts, lists); it runs inside the ordered flush. */
    fun interface Sender {
        suspend fun send(api: Api, op: QueuedOp)
    }

    private val senders = mutableMapOf<String, Sender>()

    fun register(kind: String, sender: Sender) {
        senders[kind] = sender
    }

    /** Add or replace (same [id]) a state upload and try to send it right away; it waits here while offline. */
    fun submit(kind: String, id: String, text: String): QueuedOp {
        val op = QueuedOp(id, kind, text, queue.get(id)?.ts ?: now())
        queue.upsert(op)
        refreshState()
        flush()
        return op
    }

    /** Take a queued op back (e.g. a workout discarded before it ever went out). */
    fun drop(id: String) {
        queue.remove(id)
        refreshState()
    }

    fun queued(kind: String): List<QueuedOp> = OfflineLogic.ordered(queue.all().filter { it.kind == kind })

    fun enqueueShopping(name: String, qty: Double?, unit: String?) = enqueue(
        QueuedOp.SHOPPING,
        JSONObject().put("name", name).apply { qty?.let { put("qty", it) }; unit?.let { put("unit", it) } }.toString(),
    )

    /** Call when the server is reachable again (SSE opened) or the app starts. */
    fun flush() {
        scope.launch { flushNow() }
    }

    /** The user's answer to "Send N old messages?": send them, or drop them. */
    fun answerOld(send: Boolean) {
        if (send) oldApproved = true else OfflineLogic.old(queue.all(), now()).forEach { queue.remove(it.id) }
        refreshState()
        flush()
    }

    private fun scheduleRetry() {
        if (retry?.isActive == true) return
        retry = scope.launch {
            delay(OfflineLogic.backoffMs(failures))
            retry = null // so a failing flush can schedule the next round
            failures++
            flushNow()
        }
    }

    private suspend fun flushNow() = lock.withLock {
        val a = api() ?: return@withLock
        refreshState()
        for (op in OfflineLogic.sendable(queue.all(), now(), oldApproved)) {
            try {
                send(a, op)
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) {
                    scheduleRetry()
                    return@withLock
                }
                // refused on purpose (4xx): resending cannot help; keep it marked failed so the user can Retry or Discard
                queue.setFailed(op.id, true)
                refreshState()
                continue
            }
            queue.removeSent(op) // an op changed while on the wire stays and goes again below
            refreshState()
            onSent()
        }
        failures = 0
        if (OfflineLogic.sendable(queue.all(), now(), oldApproved).isNotEmpty()) scheduleRetry()
    }

    private suspend fun send(a: Api, op: QueuedOp) {
        when (op.kind) {
            QueuedOp.CHAT -> onChatSent(a.chat(op.text, op.id))
            QueuedOp.NOTE -> a.noteAdd(op.text, op.id)
            QueuedOp.SHOPPING -> a.kitchenShoppingAction(
                JSONObject().put("action", "add").put("items", JSONArray().put(JSONObject(op.text))).put("client_id", op.id),
            )
            else -> senders[op.kind]?.send(a, op) ?: throw ApiException(400, "unknown kind")
        }
    }
}

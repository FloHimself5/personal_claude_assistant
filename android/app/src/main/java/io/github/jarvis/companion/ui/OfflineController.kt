package io.github.jarvis.companion.ui

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.OpSender
import io.github.jarvis.companion.data.OutboxItem
import io.github.jarvis.companion.data.OutboxLogic
import io.github.jarvis.companion.data.OutboxSource
import io.github.jarvis.companion.data.QueuedOp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock

data class OfflineUi(
    val pending: List<QueuedOp> = emptyList(),
    /** Items waiting for the user's yes/no before they are sent: chat texts after 5 minutes, notes and shopping after 24 h. */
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
    /** Something was queued (plans the worker, which sends it when the app is not opened again). */
    private val onQueued: () -> Unit = {},
) : OutboxSource {
    private val _state = MutableStateFlow(OfflineUi(pending = queue.all()))
    val state: StateFlow<OfflineUi> = _state
    private val lock = queue.sending
    private var retry: Job? = null
    private var failures = 0

    /** Old items the user said yes to. By id: the yes does not count for what is written later. */
    private var approved = emptySet<String>()

    private val flusher: suspend () -> Unit = { flushNow() }

    init {
        queue.onChange = { scope.launch { refreshState() } }
        queue.flusher = flusher
    }

    /** The app's pages are gone: the worker sends on its own again. */
    fun close() {
        if (queue.flusher === flusher) { queue.flusher = null; queue.onChange = null }
    }

    private fun refreshState() {
        val all = queue.all()
        val old = OfflineLogic.old(all, now()).count { it.id !in approved }
        _state.update { it.copy(pending = OfflineLogic.ordered(all), oldAsk = old) }
    }

    override val name = "offline"

    override fun items(): List<OutboxItem> = OfflineLogic.ordered(queue.all()).filter { !OfflineLogic.isHeld(it, now()) }.map { OutboxLogic.fromOp(it, name) }

    override fun retry(id: String) {
        approved = approved + id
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
        onQueued()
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

    /**
     * Add or replace (same [id]) a state upload and try to send it right away; it waits here while offline. [last]: a
     * replaced one goes behind what was queued meanwhile (see [OfflineLogic.upserted]).
     */
    fun submit(kind: String, id: String, text: String, last: Boolean = false): QueuedOp {
        val op = QueuedOp(id, kind, text, if (last) now() else queue.get(id)?.ts ?: now())
        queue.upsert(op, last)
        refreshState()
        flush()
        onQueued()
        return op
    }

    /**
     * Like [submit], but sent only after [OfflineLogic.UNDO_MS]; [takeBack] undoes it until then. The op is on disk at
     * once, so the removal also happens when the page or the app is closed meanwhile (then with the next flush).
     */
    fun submitHeld(kind: String, id: String, text: String) {
        queue.upsert(QueuedOp(id, kind, text, now(), after = now() + OfflineLogic.UNDO_MS))
        refreshState()
        flushAfterHold()
        onQueued()
    }

    /** Undo of [submitHeld]; false when it is too late (already sent). */
    fun takeBack(id: String): Boolean = (queue.get(id) != null).also { if (it) drop(id) }

    /** Whether [id] still waits here. */
    fun has(id: String): Boolean = queue.get(id) != null

    private var holding: Job? = null

    private fun flushAfterHold() {
        val next = queue.all().filter { OfflineLogic.isHeld(it, now()) }.minOfOrNull { it.after } ?: return
        holding?.cancel()
        holding = scope.launch {
            delay(next - now() + 50)
            holding = null // the flush below may plan the next one; it must not cancel itself
            flushNow()
        }
    }

    /** Take a queued op back (e.g. a workout discarded before it ever went out). */
    fun drop(id: String) {
        queue.remove(id)
        refreshState()
    }

    fun queued(kind: String): List<QueuedOp> = OfflineLogic.ordered(queue.all().filter { it.kind == kind })

    /** Call when the server is reachable again (SSE opened) or the app starts. */
    fun flush() {
        scope.launch { flushNow() }
    }

    /** The user's answer to "Send N old messages?": send them, or drop them. */
    fun answerOld(send: Boolean) {
        val old = OfflineLogic.old(queue.all(), now()).map { it.id }
        if (send) approved = approved + old else old.filter { it !in approved }.forEach { queue.remove(it) }
        refreshState()
        flush()
    }

    private fun scheduleRetry(slow: Boolean = false) {
        if (retry?.isActive == true) return
        retry = scope.launch {
            delay(if (slow) OfflineLogic.slowBackoffMs(failures) else OfflineLogic.backoffMs(failures))
            retry = null // so a failing flush can schedule the next round
            failures++
            flushNow()
        }
    }

    private suspend fun flushNow() = lock.withLock {
        val a = api() ?: return@withLock
        queue.release(now())
        flushAfterHold()
        refreshState()
        var stuck = false
        for (listed in OfflineLogic.sendable(queue.all(), now(), approved)) {
            // taken back or edited while an earlier item was on the wire: send what is queued now, or nothing
            val op = queue.get(listed.id)?.takeIf { !OfflineLogic.isHeld(it, now()) } ?: continue
            queue.markTried(op.id)
            try {
                send(a, op)
            } catch (e: CancellationException) {
                throw e // the page is gone, not a refusal
            } catch (e: Exception) {
                when (OfflineLogic.verdict(e)) {
                    OfflineLogic.Verdict.WAIT -> { scheduleRetry(); return@withLock }
                    OfflineLogic.Verdict.LOCKED -> { scheduleRetry(slow = true); return@withLock }
                    OfflineLogic.Verdict.LATER -> stuck = true
                    // resending cannot help; keep it marked failed so the user can Retry or Discard
                    OfflineLogic.Verdict.REFUSED -> { queue.setFailed(op.id, true); refreshState() }
                }
                continue
            }
            queue.removeSent(op) // an op changed while on the wire stays and goes again below
            approved = approved - op.id
            refreshState()
            onSent()
        }
        if (stuck) return@withLock scheduleRetry(slow = true)
        failures = 0
        if (OfflineLogic.sendable(queue.all(), now(), approved).isNotEmpty()) scheduleRetry()
    }

    private suspend fun send(a: Api, op: QueuedOp) {
        senders[op.kind]?.let { return it.send(a, op) }
        if (op.kind == QueuedOp.CHAT || op.kind == QueuedOp.REPLY || op.kind == QueuedOp.REMIND) onChatSent(OpSender.chat(a, op))
        else OpSender.send(a, op)
    }
}

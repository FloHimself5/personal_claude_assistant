package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID

/** One thing the user said or added while the server was unreachable. [id] is also sent as the server's `client_id`. */
data class QueuedOp(val id: String, val kind: String, val text: String, val ts: Long) {
    companion object {
        const val CHAT = "chat"
        const val SHOPPING = "shopping"
        const val NOTE = "note"
    }
}

/** Pure rules of the offline queue (unit-tested): what is queued, the order, the backoff and the old-item prompt. */
object OfflineLogic {
    const val OLD_MS = 24L * 3600 * 1000
    const val MAX_QUEUE = 200
    const val MAX_BACKOFF_MS = 60_000L

    fun newId(): String = UUID.randomUUID().toString()

    /** True for failures of the connection itself (worth queueing), false for answers the server gave on purpose. */
    fun isOffline(e: Throwable): Boolean = when (e) {
        is ApiException -> e.code in setOf(408, 502, 503, 504)
        is IOException -> true
        else -> false
    }

    /** Oldest first; ties keep their insertion order (stable sort). */
    fun ordered(ops: List<QueuedOp>): List<QueuedOp> = ops.sortedBy { it.ts }

    fun isOld(op: QueuedOp, now: Long): Boolean = now - op.ts > OLD_MS

    fun old(ops: List<QueuedOp>, now: Long): List<QueuedOp> = ops.filter { isOld(it, now) }

    /** The items a flush may send now: everything fresh, plus the old ones once the user said yes. */
    fun sendable(ops: List<QueuedOp>, now: Long, oldApproved: Boolean): List<QueuedOp> =
        ordered(ops).filter { oldApproved || !isOld(it, now) }

    /** 1 s, 2 s, 4 s ... capped at a minute; [failures] is the number of failed rounds so far (0 = first retry). */
    fun backoffMs(failures: Int): Long = (1_000L shl failures.coerceIn(0, 6)).coerceAtMost(MAX_BACKOFF_MS)

    /** Adds [op] unless an op with the same id is queued already. */
    fun withOp(ops: List<QueuedOp>, op: QueuedOp): List<QueuedOp> =
        if (ops.any { it.id == op.id }) ops else (ops + op).takeLast(MAX_QUEUE)
}

/** Small persistent queue (JSON file) of offline writes; same shape as the money outbox. */
class OfflineQueue(private val file: File) {
    private var ops: MutableList<QueuedOp>? = null

    @Synchronized
    fun all(): List<QueuedOp> = load().toList()

    @Synchronized
    fun add(op: QueuedOp) {
        val l = load()
        val n = OfflineLogic.withOp(l, op)
        l.clear()
        l.addAll(n)
        save()
    }

    @Synchronized
    fun remove(id: String) { if (load().removeAll { it.id == id }) save() }

    private fun load(): MutableList<QueuedOp> = ops ?: run {
        val l = mutableListOf<QueuedOp>()
        runCatching {
            if (file.exists()) {
                val a = JSONArray(file.readText())
                for (i in 0 until a.length()) {
                    val o = a.getJSONObject(i)
                    l += QueuedOp(o.getString("id"), o.getString("kind"), o.getString("text"), o.optLong("ts"))
                }
            }
        }
        ops = l
        l
    }

    private fun save() {
        val a = JSONArray()
        load().forEach { a.put(JSONObject().put("id", it.id).put("kind", it.kind).put("text", it.text).put("ts", it.ts)) }
        runCatching {
            val tmp = File(file.path + ".tmp")
            tmp.writeText(a.toString())
            if (!tmp.renameTo(file)) { file.writeText(a.toString()); tmp.delete() }
        }
    }
}

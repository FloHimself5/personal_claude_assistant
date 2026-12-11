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

        /** One whole workout (its latest snapshot; id `wo:<workout client id>`), sent to `/workouts/sync`. */
        const val WORKOUT = "workout"

        /** A custom exercise made offline (id `ex:<exercise client id>`), sent to `POST /workouts/exercises`. */
        const val EXERCISE = "exercise"

        /** A list item add/tick (id `list:<item client id>` or `list:<ref>:<item id>`). */
        const val LIST = "list"

        /** State uploads (the latest version wins), never "old messages" that need a yes before sending. */
        val STATE_KINDS = setOf(WORKOUT, LIST, EXERCISE)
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

    fun isOld(op: QueuedOp, now: Long): Boolean = op.kind !in QueuedOp.STATE_KINDS && now - op.ts > OLD_MS

    fun old(ops: List<QueuedOp>, now: Long): List<QueuedOp> = ops.filter { isOld(it, now) }

    /** The items a flush may send now: everything fresh, plus the old ones once the user said yes. */
    fun sendable(ops: List<QueuedOp>, now: Long, oldApproved: Boolean): List<QueuedOp> =
        ordered(ops).filter { oldApproved || !isOld(it, now) }

    /** 1 s, 2 s, 4 s ... capped at a minute; [failures] is the number of failed rounds so far (0 = first retry). */
    fun backoffMs(failures: Int): Long = (1_000L shl failures.coerceIn(0, 6)).coerceAtMost(MAX_BACKOFF_MS)

    /** Adds [op] unless an op with the same id is queued already. */
    fun withOp(ops: List<QueuedOp>, op: QueuedOp): List<QueuedOp> =
        if (ops.any { it.id == op.id }) ops else (ops + op).takeLast(MAX_QUEUE)

    /**
     * [op] replaces the queued op with the same id (new text, but the first time and place stay, so the
     * order of the outbox holds); a new id is appended. One entry per workout or list item, latest version.
     */
    fun upserted(ops: List<QueuedOp>, op: QueuedOp): List<QueuedOp> {
        val i = ops.indexOfFirst { it.id == op.id }
        return if (i < 0) (ops + op).takeLast(MAX_QUEUE) else ops.toMutableList().also { it[i] = it[i].copy(text = op.text, kind = op.kind) }
    }

    /** [ops] without [sent] when it is unchanged; an op edited while it was on the wire stays to go again. */
    fun withoutSent(ops: List<QueuedOp>, sent: QueuedOp): List<QueuedOp> = ops.filterNot { it.id == sent.id && it.text == sent.text }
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

    /** Add or replace (same id) keeping the first place in the outbox; see [OfflineLogic.upserted]. */
    @Synchronized
    fun upsert(op: QueuedOp) = replace(OfflineLogic.upserted(load(), op))

    /** Remove [op] after it was sent, unless it changed meanwhile. True when it was removed. */
    @Synchronized
    fun removeSent(op: QueuedOp): Boolean {
        val l = load()
        val n = OfflineLogic.withoutSent(l, op)
        if (n.size == l.size) return false
        replace(n)
        return true
    }

    @Synchronized
    fun get(id: String): QueuedOp? = load().firstOrNull { it.id == id }

    private fun replace(n: List<QueuedOp>) {
        val l = load()
        l.clear()
        l.addAll(n)
        save()
    }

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
        writeAtomic(file, a.toString())
    }
}

/** Write via a temp file and rename, so a crash mid-write never leaves half a file. */
internal fun writeAtomic(file: File, text: String) {
    runCatching {
        file.parentFile?.mkdirs()
        val tmp = File(file.path + ".tmp")
        tmp.writeText(text)
        if (!tmp.renameTo(file)) { file.writeText(text); tmp.delete() }
    }
}

/**
 * Last good server answers (JSON text by key, e.g. `lists`, `notes`, `workouts/pack`), so pages stay readable
 * without a connection. Written whenever a fetch succeeds; read when one fails for lack of signal.
 */
class OfflineCache(private val file: File) {
    private var data: JSONObject? = null

    @Synchronized
    fun get(key: String): String? = load().optJSONObject(key)?.optString("v")?.takeIf { it.isNotEmpty() }

    @Synchronized
    fun getJson(key: String): JSONObject? = get(key)?.let { runCatching { JSONObject(it) }.getOrNull() }

    /** When [key] was stored (ms), or null. */
    @Synchronized
    fun savedAt(key: String): Long? = load().optJSONObject(key)?.optLong("t")

    @Synchronized
    fun put(key: String, value: String, now: Long = System.currentTimeMillis()) {
        val d = load()
        d.put(key, JSONObject().put("v", value).put("t", now))
        if (d.length() > MAX_KEYS) { // drop the oldest entries
            val keys = d.keys().asSequence().toList().sortedBy { d.optJSONObject(it)?.optLong("t") ?: 0L }
            keys.take(d.length() - MAX_KEYS).forEach { d.remove(it) }
        }
        writeAtomic(file, d.toString())
    }

    fun put(key: String, value: JSONObject) = put(key, value.toString())

    @Synchronized
    fun clear() {
        data = JSONObject()
        file.delete()
    }

    private fun load(): JSONObject = data ?: (runCatching { if (file.exists()) JSONObject(file.readText()) else null }.getOrNull() ?: JSONObject()).also { data = it }

    companion object {
        const val MAX_KEYS = 120
    }
}

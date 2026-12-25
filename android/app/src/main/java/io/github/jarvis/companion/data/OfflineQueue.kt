package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID

/** One thing the user said or added while the server was unreachable. [id] is also sent as the server's `client_id`. */
data class QueuedOp(
    val id: String,
    val kind: String,
    val text: String,
    val ts: Long,
    val failed: Boolean = false,
    /** Not to be sent before this time (ms): a removal that can still be undone. 0 = send right away. */
    val after: Long = 0,
) {
    companion object {
        const val CHAT = "chat"
        const val SHOPPING = "shopping"
        const val NOTE = "note"

        /** One whole workout (its latest snapshot; id `wo:<workout client id>`), sent to `/workouts/sync`. */
        const val WORKOUT = "workout"

        /** A custom exercise made offline (id `ex:<exercise client id>`), sent to `POST /workouts/exercises`. */
        const val EXERCISE = "exercise"

        /** A workout type edit made offline (id `tpl:<type id>`, JSON = PUT body + `id`; the latest edit wins; a stale revision is refetched). */
        const val TEMPLATE = "template"

        /** A workout type created offline (id `tplc:<client id>`, JSON = POST body with `client_id`). */
        const val TEMPLATE_NEW = "template_new"

        /** "Apply the proposals" of a finished workout (id `apply:<workout id>`, JSON `{exercise_ids}`); idempotent on the server. */
        const val APPLY = "wo_apply"

        /** A list item add/tick (id `list:<item client id>` or `list:<ref>:<item id>`). */
        const val LIST = "list"

        /** An Interests edit made offline (JSON `{op: dismiss|patch|mute|forget, id, ...}`), sent in order; last write wins. */
        const val INTEREST = "interest"

        /** One Learn card rating given offline (JSON `{card_id, rating, seconds}`; id = the server's dedupe `client_id`). */
        const val REVIEW = "review"

        /** A note pin/edit/delete made offline (JSON `{op, id, ...}`; id `ne:<op>:<note id>`, the latest one wins). */
        const val NOTE_EDIT = "note_edit"

        /** A list item edit/delete made offline (JSON `{op, ref, item_id, text?}`; id `le:<op>:<ref>:<item id>`). */
        const val LIST_EDIT = "list_edit"

        /** A todo add/complete/edit/delete made offline (JSON `{op, ...}`; id `td:<op>:<todo id>`; see TodosLogic). */
        const val TODO = "todo"

        /** A chat message deleted while offline (id `cd:<message id>`, text = message id); the server's delete is idempotent. */
        const val CHAT_DELETE = "chat_delete"

        /** A shopping item ticked or deleted (JSON `{action: check|remove, id, name}`; id `se:<action>:<item id>`; see ShoppingOffline). */
        const val SHOP_EDIT = "shop_edit"

        /** A quick capture (JSON `{text, at}`; id = the server's dedupe `client_id`); its own time goes along, so it needs no "send old items?". */
        const val CAPTURE = "capture"

        /** Archive mails (JSON `{ids, mark_read}`, never mail content; id `ma:<uuid>`); archiving twice does nothing. */
        const val MAIL_ARCHIVE = "mail_archive"

        /** A chat message typed into a notification (JSON `{text, reply_to?}`; id = `client_msg_id`). */
        const val REPLY = "reply"

        /** A quick expense from the tile (JSON = the `POST /money/entries` body; id = its uuid). */
        const val EXPENSE = "expense"

        /** An idea (JSON `{text}`; id = the server's dedupe `client_id`). */
        const val IDEA = "idea"

        /** A day's journal line (JSON `{day, text, base}`; id `jr:<day>`, the latest one wins; [base] = what it replaces). */
        const val JOURNAL = "journal"

        /** State uploads (the latest version wins), never "old messages" that need a yes before sending. */
        val STATE_KINDS = setOf(CHAT_DELETE, WORKOUT, TEMPLATE, TEMPLATE_NEW, APPLY, LIST, EXERCISE, INTEREST, REVIEW, NOTE_EDIT, LIST_EDIT, TODO, SHOP_EDIT, CAPTURE, MAIL_ARCHIVE, EXPENSE, IDEA, JOURNAL)
    }
}

/** Pure rules of the offline queue (unit-tested): what is queued, the order, the backoff and the old-item prompt. */
object OfflineLogic {
    const val OLD_MS = 24L * 3600 * 1000
    const val MAX_BACKOFF_MS = 60_000L

    /** How long a removal waits in the queue so that Undo can take it back before anyone else sees it. */
    const val UNDO_MS = 10_000L

    /** Still inside its undo time. A time far ahead (the phone's clock was set back) does not hold an op for ever. */
    fun isHeld(op: QueuedOp, now: Long): Boolean = op.after - now in 1..UNDO_MS

    fun newId(): String = UUID.randomUUID().toString()

    /** True for failures of the connection itself (worth queueing), false for answers the server gave on purpose. */
    fun isOffline(e: Throwable): Boolean = when (e) {
        is ApiException -> e.code in setOf(408, 502, 503, 504)
        is IOException -> true
        else -> false
    }

    /** Oldest first; ties keep their insertion order (stable sort). */
    fun ordered(ops: List<QueuedOp>): List<QueuedOp> = ops.sortedBy { it.ts }

    fun isOld(op: QueuedOp, now: Long): Boolean = !op.failed && op.kind !in QueuedOp.STATE_KINDS && now - op.ts > OLD_MS

    fun old(ops: List<QueuedOp>, now: Long): List<QueuedOp> = ops.filter { isOld(it, now) }

    /** The items a flush may send now: everything fresh, plus the old ones once the user said yes. */
    fun sendable(ops: List<QueuedOp>, now: Long, oldApproved: Boolean): List<QueuedOp> =
        ordered(ops).filter { !it.failed && !isHeld(it, now) && (oldApproved || !isOld(it, now)) }

    /** 1 s, 2 s, 4 s ... capped at a minute; [failures] is the number of failed rounds so far (0 = first retry). */
    fun backoffMs(failures: Int): Long = (1_000L shl failures.coerceIn(0, 6)).coerceAtMost(MAX_BACKOFF_MS)

    /** Adds [op] unless an op with the same id is queued already. No cap: dropping the oldest would lose it silently. */
    fun withOp(ops: List<QueuedOp>, op: QueuedOp): List<QueuedOp> =
        if (ops.any { it.id == op.id }) ops else ops + op

    /**
     * [op] replaces the queued op with the same id (new text, but the first time and place stay, so the
     * order of the outbox holds); a new id is appended. One entry per workout or list item, latest version.
     */
    fun upserted(ops: List<QueuedOp>, op: QueuedOp): List<QueuedOp> {
        val i = ops.indexOfFirst { it.id == op.id }
        return if (i < 0) ops + op else ops.toMutableList().also { it[i] = it[i].copy(text = op.text, kind = op.kind, failed = false, after = op.after) }
    }

    /** [ops] without [sent] when it is unchanged; an op edited while it was on the wire stays to go again. */
    fun withoutSent(ops: List<QueuedOp>, sent: QueuedOp): List<QueuedOp> = ops.filterNot { it.id == sent.id && it.text == sent.text }
}

/** Small persistent queue (JSON file) of offline writes; same shape as the money outbox. */
class OfflineQueue(private val file: File) {
    private var ops: MutableList<QueuedOp>? = null

    /** Called after every change, also one made outside the app's own screens (quick capture, its worker). */
    @Volatile var onChange: (() -> Unit)? = null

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

    /** Mark an op the server refused (kept for Retry / Discard instead of being dropped) or clear that mark. */
    @Synchronized
    fun setFailed(id: String, failed: Boolean) {
        val l = load()
        val i = l.indexOfFirst { it.id == id }
        if (i >= 0 && l[i].failed != failed) { l[i] = l[i].copy(failed = failed); save() }
    }

    /** Undo time over: the op becomes an ordinary waiting one (also for the sync chip). */
    @Synchronized
    fun release(now: Long) {
        val l = load()
        if (l.any { it.after != 0L && !OfflineLogic.isHeld(it, now) }) replace(l.map { if (OfflineLogic.isHeld(it, now)) it else it.copy(after = 0) })
    }

    /** Forget every queued op (unpair: they belong to the server just left). */
    @Synchronized
    fun clear() = replace(emptyList())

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
                    l += QueuedOp(o.getString("id"), o.getString("kind"), o.getString("text"), o.optLong("ts"), o.optBoolean("failed"), o.optLong("after"))
                }
            }
        }
        ops = l
        l
    }

    private fun save() {
        val a = JSONArray()
        load().forEach { a.put(JSONObject().put("id", it.id).put("kind", it.kind).put("text", it.text).put("ts", it.ts).put("failed", it.failed).put("after", it.after)) }
        writeAtomic(file, a.toString())
        onChange?.invoke()
    }

    companion object {
        @Volatile private var instance: OfflineQueue? = null

        /** The app's one queue: a second object on the same file would overwrite what the first one added. */
        fun shared(ctx: android.content.Context): OfflineQueue =
            instance ?: synchronized(this) { instance ?: OfflineQueue(File(ctx.applicationContext.filesDir, "offline_queue.json")).also { instance = it } }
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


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
    /** It was sent at least once without a clear answer: the server may have it already. */
    val tried: Boolean = false,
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

        /** A shopping item ticked or deleted (JSON `{action: check|remove, id, name}`; id `se:<action>:<item id>`), or an add taken back (`{action: cancel, client_id, name}`; the add's id); see ShoppingOffline. */
        const val SHOP_EDIT = "shop_edit"

        /** A quick capture (JSON `{text, at}`; id = the server's dedupe `client_id`); its own time goes along, so it needs no "send old items?". */
        const val CAPTURE = "capture"

        /** Archive mails (JSON `{ids, mark_read}`, never mail content; id `ma:<uuid>`); archiving twice does nothing. */
        const val MAIL_ARCHIVE = "mail_archive"

        /** A chat message typed into a notification (JSON `{text, reply_to?}`; id = `client_msg_id`). */
        const val REPLY = "reply"

        /** "Remind me tomorrow" pressed on a notification (JSON `{text}`; id = `client_msg_id`): fine to send hours later, its own time goes along. */
        const val REMIND = "remind"

        /** A quick expense from the tile (JSON = the `POST /money/entries` body; id = its uuid). */
        const val EXPENSE = "expense"

        /** An idea (JSON `{text}`; id = the server's dedupe `client_id`). */
        const val IDEA = "idea"

        /** A day's journal line (JSON `{day, text, base}`; id `jr:<day>`, the latest one wins; base = the text or texts it replaces). */
        const val JOURNAL = "journal"

        /** State uploads (the latest version wins), never "old messages" that need a yes before sending. */
        val STATE_KINDS = setOf(CHAT_DELETE, WORKOUT, TEMPLATE, TEMPLATE_NEW, APPLY, LIST, EXERCISE, INTEREST, REVIEW, NOTE_EDIT, LIST_EDIT, TODO, SHOP_EDIT, CAPTURE, MAIL_ARCHIVE, EXPENSE, IDEA, JOURNAL, REMIND)
    }
}

/** Pure rules of the offline queue (unit-tested): what is queued, the order, the backoff and the old-item prompt. */
object OfflineLogic {
    const val OLD_MS = 24L * 3600 * 1000

    /** A chat text can be an order ("turn on the heater"): after this time it is sent only when the user says so again. */
    const val CHAT_ASK_MS = 5L * 60 * 1000
    const val MAX_BACKOFF_MS = 60_000L
    const val MAX_SLOW_MS = 15L * 60 * 1000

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

    enum class Verdict {
        /** No connection, or "slow down": the whole queue waits. */
        WAIT,

        /** This phone is not let in (the token was revoked, or the server is just being set up): everything waits, and longer. */
        LOCKED,

        /** The server tripped over this one (5xx): it waits, the others go on. */
        LATER,

        /** Refused on purpose: sending it again cannot help, the user decides (Retry / Discard). */
        REFUSED,
    }

    fun verdict(e: Throwable): Verdict = when {
        isOffline(e) -> Verdict.WAIT
        e !is ApiException -> Verdict.REFUSED
        e.code == 429 -> Verdict.WAIT
        e.code == 401 -> Verdict.LOCKED
        e.code >= 500 -> Verdict.LATER
        else -> Verdict.REFUSED
    }

    /** Oldest first; ties keep their insertion order (stable sort). */
    fun ordered(ops: List<QueuedOp>): List<QueuedOp> = ops.sortedBy { it.ts }

    fun isOld(op: QueuedOp, now: Long): Boolean {
        val limit = if (op.kind == QueuedOp.CHAT || op.kind == QueuedOp.REPLY) CHAT_ASK_MS else OLD_MS
        return !op.failed && op.kind !in QueuedOp.STATE_KINDS && now - op.ts > limit
    }

    fun old(ops: List<QueuedOp>, now: Long): List<QueuedOp> = ops.filter { isOld(it, now) }

    /** The items a flush may send now: everything fresh, plus the old ones the user said yes to ([approved] ids). */
    fun sendable(ops: List<QueuedOp>, now: Long, approved: Set<String> = emptySet()): List<QueuedOp> =
        ordered(ops).filter { !it.failed && !isHeld(it, now) && (it.id in approved || !isOld(it, now)) }

    /** 1 s, 2 s, 4 s ... capped at a minute; [failures] is the number of failed rounds so far (0 = first retry). */
    fun backoffMs(failures: Int): Long = (1_000L shl failures.coerceIn(0, 6)).coerceAtMost(MAX_BACKOFF_MS)

    /** For what the server answered with an error: 5 s, 10 s, 20 s ... up to a quarter of an hour. */
    fun slowBackoffMs(failures: Int): Long = (5_000L shl failures.coerceIn(0, 8)).coerceAtMost(MAX_SLOW_MS)

    /** Adds [op] unless an op with the same id is queued already. No cap: dropping the oldest would lose it silently. */
    fun withOp(ops: List<QueuedOp>, op: QueuedOp): List<QueuedOp> =
        if (ops.any { it.id == op.id }) ops else ops + op

    /**
     * [op] replaces the queued op with the same id (new text, but the first time and place stay, so the
     * order of the outbox holds); a new id is appended. One entry per workout or list item, latest version.
     * [last]: it goes behind everything queued meanwhile (a second edit must win over what was changed in between).
     */
    fun upserted(ops: List<QueuedOp>, op: QueuedOp, last: Boolean = false): List<QueuedOp> {
        val i = ops.indexOfFirst { it.id == op.id }
        if (last && i >= 0) return ops.filterIndexed { n, _ -> n != i } + op.copy(tried = ops[i].tried)
        return if (i < 0) ops + op else ops.toMutableList().also { it[i] = it[i].copy(text = op.text, kind = op.kind, failed = false, after = op.after) }
    }

    /** [ops] without [sent] when it is unchanged; an op edited while it was on the wire stays to go again. */
    fun withoutSent(ops: List<QueuedOp>, sent: QueuedOp): List<QueuedOp> = ops.filterNot { it.id == sent.id && it.text == sent.text }
}

/** Small persistent queue (JSON file) of offline writes; same shape as the money outbox. */
class OfflineQueue(private val file: File) {
    private var ops: MutableList<QueuedOp>? = null

    /** One sender at a time: the app's flush and [OutboxWorker]. */
    val sending = kotlinx.coroutines.sync.Mutex()

    /** The running app's flush; the worker uses it, so that the open pages follow what it sends. */
    @Volatile var flusher: (suspend () -> Unit)? = null

    /** Called after every change, also one made outside the app's own screens (quick capture, its worker). */
    @Volatile var onChange: (() -> Unit)? = null

    @Synchronized
    fun all(): List<QueuedOp> = load().toList()

    /** False when it could not be written to the phone's storage (it is then kept until the app ends). */
    @Synchronized
    fun add(op: QueuedOp): Boolean = replace(OfflineLogic.withOp(load(), op))

    @Synchronized
    fun remove(id: String) { if (load().removeAll { it.id == id }) save() }

    /** Add or replace (same id) keeping the first place in the outbox; see [OfflineLogic.upserted]. */
    @Synchronized
    fun upsert(op: QueuedOp, last: Boolean = false): Boolean = replace(OfflineLogic.upserted(load(), op, last))

    /** [id] is about to be sent: from now on the server may have it, whatever becomes of the answer. */
    @Synchronized
    fun markTried(id: String) {
        val l = load()
        val i = l.indexOfFirst { it.id == id }
        if (i >= 0 && !l[i].tried) { l[i] = l[i].copy(tried = true); save() }
    }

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

    /** Forget every queued op (they belong to another person or server). */
    @Synchronized
    fun clear() {
        replace(emptyList())
        QueueFile.dropDamaged(file)
    }

    private fun replace(n: List<QueuedOp>): Boolean {
        val l = load()
        l.clear()
        l.addAll(n)
        return save()
    }

    private fun load(): MutableList<QueuedOp> = ops ?: QueueFile.read(file) { o ->
        QueuedOp(o.getString("id"), o.getString("kind"), o.getString("text"), o.optLong("ts"), o.optBoolean("failed"), o.optLong("after"), o.optBoolean("tried"))
    }.toMutableList().also { ops = it }

    private fun save(): Boolean {
        val rows = load().map { JSONObject().put("id", it.id).put("kind", it.kind).put("text", it.text).put("ts", it.ts).put("failed", it.failed).put("after", it.after).put("tried", it.tried) }
        return QueueFile.write(file, rows).also { onChange?.invoke() }
    }

    companion object {
        @Volatile private var instance: OfflineQueue? = null

        /** The app's one queue: a second object on the same file would overwrite what the first one added. */
        fun shared(ctx: android.content.Context): OfflineQueue =
            instance ?: synchronized(this) { instance ?: OfflineQueue(File(ctx.applicationContext.filesDir, "offline_queue.json")).also { instance = it } }
    }
}

/** What went wrong with a queue file, until the user has read it (a dialog in the app). */
object QueueTrouble {
    enum class Kind { DAMAGED, NOT_SAVED }

    val state = kotlinx.coroutines.flow.MutableStateFlow<Kind?>(null)

    fun report(k: Kind) { state.value = k }

    fun seen() { state.value = null }
}

/** The JSON file behind a queue of unsent changes: nothing in it may disappear without a word. */
internal object QueueFile {
    private const val ASIDE = ".damaged-"

    /** The entries of [file]. A damaged file is kept beside it before anything overwrites it, and what can still be read is used. */
    fun <T> read(file: File, parse: (JSONObject) -> T): List<T> {
        if (!file.exists()) return emptyList()
        val text = runCatching { file.readText() }.getOrNull()
        val found = text?.let(::objects)
        val rows = found?.first.orEmpty().map { runCatching { parse(it) }.getOrNull() }
        if (found == null || found.second || null in rows) {
            runCatching { file.copyTo(File(file.path + ASIDE + System.currentTimeMillis()), overwrite = true) }
            QueueTrouble.report(QueueTrouble.Kind.DAMAGED)
        }
        return rows.filterNotNull()
    }

    fun write(file: File, rows: List<JSONObject>): Boolean =
        writeAtomic(file, JSONArray(rows).toString()).also { if (!it) QueueTrouble.report(QueueTrouble.Kind.NOT_SAVED) }

    fun dropDamaged(file: File) {
        file.absoluteFile.parentFile?.listFiles { f -> f.name.startsWith(file.name + ASIDE) }?.forEach { it.delete() }
    }

    /** The objects of the array in [text] and whether something in it was unreadable. */
    private fun objects(text: String): Pair<List<JSONObject>, Boolean> {
        runCatching { JSONArray(text) }.getOrNull()?.let { a ->
            val l = (0 until a.length()).mapNotNull { a.optJSONObject(it) }
            return l to (l.size != a.length())
        }
        // half a file: every complete {...} on the outer level is still an entry
        val out = mutableListOf<JSONObject>()
        var depth = 0
        var start = 0
        var quoted = false
        var i = 0
        while (i < text.length) {
            when (text[i]) {
                '\\' -> if (quoted) i++
                '"' -> quoted = !quoted
                '{' -> if (!quoted && depth++ == 0) start = i
                '}' -> if (!quoted && depth > 0 && --depth == 0) runCatching { JSONObject(text.substring(start, i + 1)) }.onSuccess { out += it }
            }
            i++
        }
        return out to true
    }
}

/** Write via a temp file and rename, so a crash mid-write never leaves half a file. False when it did not work. */
internal fun writeAtomic(file: File, text: String): Boolean = runCatching {
    file.parentFile?.mkdirs()
    val tmp = File(file.path + ".tmp")
    tmp.writeText(text)
    if (!tmp.renameTo(file)) { file.writeText(text); tmp.delete() }
}.isSuccess


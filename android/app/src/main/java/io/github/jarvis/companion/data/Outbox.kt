package io.github.jarvis.companion.data

import org.json.JSONObject
import java.io.File

/**
 * One queued write as the sync sheet shows it. [id] is the write's `client_id` (the server dedupes on it);
 * [kind] is `chat`, `shopping`, `note`, `money.add`, `upload.photo` ...; [label] a short preview of the content.
 */
data class OutboxItem(val source: String, val id: String, val kind: String, val label: String, val ts: Long, val failed: Boolean = false)

/** Something that queues writes for later: the offline queue, the money outbox, the upload queue. */
interface OutboxSource {
    val name: String
    fun items(): List<OutboxItem>

    /** Try this item again now (clears a failed mark and flushes). */
    fun retry(id: String)

    /** Give this item up. */
    fun discard(id: String)
}

/** What the header chip says: [count] waiting, [failed] of them refused, [agoMin] since the last sync (null = never). */
data class SyncChip(val count: Int, val failed: Int, val agoMin: Int?)

/** Pure rules of the unified outbox (unit-tested). */
object OutboxLogic {
    const val PREVIEW = 60

    /** All sources in one list, oldest first. */
    fun merge(sources: List<OutboxSource>): List<OutboxItem> = sources.flatMap { it.items() }.sortedBy { it.ts }

    /** The chip shows only while something waits (or failed); null = hide it. */
    fun chip(items: List<OutboxItem>, lastSynced: Long, now: Long): SyncChip? =
        if (items.isEmpty()) null
        else SyncChip(items.size, items.count { it.failed }, if (lastSynced > 0) ((now - lastSynced).coerceAtLeast(0) / 60_000).toInt() else null)

    fun preview(text: String): String = text.trim().replace(Regex("\\s+"), " ").let { if (it.length > PREVIEW) it.take(PREVIEW - 1) + "…" else it }

    /** A readable line for a queued op (`text` is chat text, a note, or the JSON of a shopping add / state upload). */
    fun label(kind: String, text: String): String = when (kind) {
        QueuedOp.SHOPPING, QueuedOp.SHOP_EDIT -> runCatching { JSONObject(text).optString("name") }.getOrNull().orEmpty().ifBlank { text }.let(::preview)
        QueuedOp.CHAT, QueuedOp.NOTE -> preview(text)
        QueuedOp.MAIL_ARCHIVE -> runCatching { JSONObject(text).getJSONArray("ids").length() }.getOrDefault(1).toString()
        else -> runCatching { JSONObject(text).let { it.optString("title").ifBlank { it.optString("name") }.ifBlank { it.optString("text") }.ifBlank { it.optString("description") } } }
            .getOrNull().orEmpty().ifBlank { kind }.let(::preview)
    }

    fun fromOp(op: QueuedOp, source: String = "offline") = OutboxItem(source, op.id, op.kind, label(op.kind, op.text), op.ts, op.failed)

    fun fromMoney(op: MoneyOp) = OutboxItem(
        "money", op.id, "money.${op.kind}",
        preview(op.body.optString("description").ifBlank { op.entryId }), op.ts,
    )

    /** Every queued write must carry a client id (the server's idempotency key); anything else cannot be replayed safely. */
    fun hasClientId(item: OutboxItem) = item.id.isNotBlank()
}

/** The sources of the app in one place, plus the time of the last successful send (kept in a small file). */
class OutboxHub(private val sources: List<OutboxSource>, private val stamp: File? = null, private val now: () -> Long = System::currentTimeMillis) {
    @Volatile private var last: Long = runCatching { stamp?.readText()?.trim()?.toLong() }.getOrNull() ?: 0L

    val lastSynced: Long get() = last

    fun items(): List<OutboxItem> = OutboxLogic.merge(sources)

    fun markSynced() {
        last = now()
        stamp?.let { writeAtomic(it, last.toString()) }
    }

    fun retry(item: OutboxItem) = sources.firstOrNull { it.name == item.source }?.retry(item.id)

    fun discard(item: OutboxItem) = sources.firstOrNull { it.name == item.source }?.discard(item.id)

    fun retryAll() = items().forEach(::retry)
}

package io.github.jarvis.companion.data

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.jarvis.companion.capture.CaptureOutbox
import io.github.jarvis.companion.location.Uploader
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * What is entered outside the app's own screens (quick capture, quick expense, a reply in a notification, a tick on the
 * widget) and could not be sent. It waits in the shared [OfflineQueue]; the app's flush sends it, or [OutboxWorker] when
 * the app is not opened again. Both may try the same op: every one of them is safe to repeat.
 */
object BackgroundSends {
    val KINDS = setOf(QueuedOp.CAPTURE, QueuedOp.REPLY, QueuedOp.EXPENSE, QueuedOp.SHOP_EDIT)

    fun reply(id: String, text: String, replyTo: String?, now: Long) =
        QueuedOp(id, QueuedOp.REPLY, JSONObject().put("text", text).apply { replyTo?.let { put("reply_to", it) } }.toString(), now)

    /** `POST /chat`; the server knows the id from a first try whose answer got lost. */
    suspend fun sendReply(api: Api, op: QueuedOp): Message =
        JSONObject(op.text).let { api.chat(it.optString("text"), op.id, it.optString("reply_to").ifEmpty { null }) }

    /** What the worker may send now: nothing held for Undo, refused, or so old that the app asks first. */
    fun due(ops: List<QueuedOp>, now: Long): List<QueuedOp> = OfflineLogic.sendable(ops, now, oldApproved = false).filter { it.kind in KINDS }

    /** Sends one op and takes it off [queue]; false = try again later. A refusal stays in the sync list. */
    suspend fun trySend(api: Api, queue: OfflineQueue, op: QueuedOp): Boolean {
        if (op.kind == QueuedOp.CAPTURE) return CaptureOutbox.trySend(api, queue, op) !is CaptureOutbox.Outcome.Later
        if (queue.get(op.id) == null) return true // the app was faster
        try {
            when (op.kind) {
                QueuedOp.REPLY -> sendReply(api, op)
                QueuedOp.EXPENSE -> api.moneyAdd(JSONObject(op.text))
                QueuedOp.SHOP_EDIT -> JSONObject(op.text).let { o ->
                    try {
                        api.kitchenShoppingAction(JSONObject().put("action", o.optString("action")).put("id", o.optInt("id")))
                    } catch (e: ApiException) {
                        if (e.code != 404) throw e // 404: someone else ticked or deleted it
                    }
                }
            }
        } catch (e: Exception) {
            if (UploadLogic.outcome(e) == UploadLogic.Outcome.RETRY) return false
            queue.setFailed(op.id, true)
            return true
        }
        queue.removeSent(op)
        return true
    }

    /** Keeps [op] on disk and plans the worker. */
    fun keep(ctx: Context, op: QueuedOp) {
        OfflineQueue.shared(ctx).upsert(op)
        OutboxWorker.schedule(ctx)
    }
}

/** Sends [BackgroundSends] once there is a connection, also when the app is not opened again. */
class OutboxWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val queue = OfflineQueue.shared(applicationContext)
        val due = BackgroundSends.due(queue.all(), System.currentTimeMillis())
        if (due.isEmpty()) return Result.success()
        val api = Uploader.api(applicationContext) ?: return Result.success() // unpaired: the queue is cleared with it
        val done = due.map { BackgroundSends.trySend(api, queue, it) }
        return if (done.all { it }) Result.success() else Result.retry()
    }

    companion object {
        fun schedule(ctx: Context) {
            val req = OneTimeWorkRequestBuilder<OutboxWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setInitialDelay(20, TimeUnit.SECONDS) // whoever queued it tries first
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(ctx).enqueueUniqueWork("outbox", ExistingWorkPolicy.REPLACE, req)
        }
    }
}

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
import io.github.jarvis.companion.R
import io.github.jarvis.companion.capture.CaptureOutbox
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.ui.AppLocale
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * What waits in the shared [OfflineQueue] is sent by the app's flush, or by [OutboxWorker] when the app is not opened
 * again. Both may try the same op: every one of them is safe to repeat.
 */
object BackgroundSends {
    fun reply(id: String, text: String, replyTo: String?, now: Long) =
        QueuedOp(id, QueuedOp.REPLY, JSONObject().put("text", text).apply { replyTo?.let { put("reply_to", it) } }.toString(), now)

    fun remind(id: String, text: String, now: Long) = QueuedOp(id, QueuedOp.REMIND, JSONObject().put("text", text).toString(), now)

    /**
     * The op of a notification button that may wait for a connection: only "tomorrow". Every other one is an order given
     * now ("lights off"); carried out hours later it would do harm, so it is sent at once or not at all.
     */
    fun forButton(button: String?, title: String, now: Long): QueuedOp? =
        if (button == "TOMORROW") remind(OfflineLogic.newId(), "Erinnere mich morgen: $title", now) else null

    /** What the worker may send now: nothing held for Undo, refused, or so old that the app asks first. */
    fun due(ops: List<QueuedOp>, now: Long): List<QueuedOp> = OfflineLogic.sendable(ops, now).filter { it.kind in OpSender.KINDS }

    /** Sends one op and takes it off [queue]. A refusal stays in the sync list. */
    suspend fun trySend(api: Api, queue: OfflineQueue, op: QueuedOp): CaptureOutbox.Outcome {
        if (op.kind == QueuedOp.CAPTURE) return CaptureOutbox.trySend(api, queue, op)
        val current = queue.get(op.id) ?: return CaptureOutbox.Outcome.Filed(null) // the app was faster
        queue.markTried(op.id)
        try {
            OpSender.send(api, current)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            if (OfflineLogic.verdict(e) != OfflineLogic.Verdict.REFUSED) return CaptureOutbox.Outcome.Later
            queue.setFailed(op.id, true)
            return CaptureOutbox.Outcome.Refused((e as? ApiException)?.message ?: e.javaClass.simpleName)
        }
        queue.removeSent(current)
        return CaptureOutbox.Outcome.Filed(null)
    }

    /** Outlives the sheet it was entered in. */
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    /** Keeps [op] on disk, then sends it; the worker takes over when that does not work out. */
    suspend fun save(ctx: Context, api: Api, op: QueuedOp): CaptureOutbox.Outcome {
        val app = ctx.applicationContext
        val queue = OfflineQueue.shared(app)
        val kept = queue.upsert(op)
        OutboxWorker.schedule(app)
        val out = scope.async { trySend(api, queue, op) }.await()
        // the phone's storage is full and there is no connection: do not promise that it is safe
        return if (out == CaptureOutbox.Outcome.Later && !kept) CaptureOutbox.Outcome.Refused(AppLocale.wrap(app).getString(R.string.queue_not_saved)) else out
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
        queue.release(System.currentTimeMillis())
        if (BackgroundSends.due(queue.all(), System.currentTimeMillis()).isEmpty()) return Result.success()
        val api = Uploader.api(applicationContext) ?: return Result.success() // unpaired: pairing again sends it
        val app = queue.flusher
        if (app != null) app()
        else queue.sending.withLock { BackgroundSends.due(queue.all(), System.currentTimeMillis()).forEach { BackgroundSends.trySend(api, queue, it) } }
        return if (BackgroundSends.due(queue.all(), System.currentTimeMillis()).isEmpty()) Result.success() else Result.retry()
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

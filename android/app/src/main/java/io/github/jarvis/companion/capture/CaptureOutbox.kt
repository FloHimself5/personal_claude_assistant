package io.github.jarvis.companion.capture

import android.content.Context
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.BackgroundSends
import io.github.jarvis.companion.data.OfflineQueue
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.UploadLogic
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject

/**
 * Quick captures go into the shared outbox before anything is sent, so the text is safe however the sheet ends.
 * Three senders look after them (the sheet, the app's flush, the worker); [post] lets one through at a time.
 */
object CaptureOutbox {
    /** What became of a capture: filed ([result] null = another sender was faster), waiting for a connection, or refused. */
    sealed interface Outcome {
        data class Filed(val result: CaptureResult?) : Outcome
        data object Later : Outcome
        data class Refused(val message: String) : Outcome
    }

    private val lock = Mutex()

    /** [now] goes along as `at`: "tomorrow" counts from when it was written, not from when it could be sent. */
    fun op(id: String, text: String, now: Long) =
        QueuedOp(id, QueuedOp.CAPTURE, JSONObject().put("text", text.trim()).put("at", now / 1000).toString(), now)

    /** Sends [op] if it is still queued and takes it off the queue; null when another sender did that already. */
    suspend fun post(api: Api, queue: OfflineQueue, op: QueuedOp): CaptureResult? = lock.withLock {
        val current = queue.get(op.id) ?: return@withLock null
        queue.markTried(op.id)
        val o = JSONObject(current.text)
        api.capture(o.optString("text"), current.id, o.optLong("at")).also { queue.removeSent(current) }
    }

    suspend fun trySend(api: Api, queue: OfflineQueue, op: QueuedOp): Outcome = try {
        Outcome.Filed(post(api, queue, op))
    } catch (e: kotlinx.coroutines.CancellationException) {
        throw e
    } catch (e: Exception) {
        if (UploadLogic.outcome(e) == UploadLogic.Outcome.RETRY) Outcome.Later
        else {
            queue.setFailed(op.id, true) // stays in the sync list for Retry / Discard
            Outcome.Refused((e as? ApiException)?.message ?: e.javaClass.simpleName)
        }
    }

    /** Keeps the text on disk, then sends it; the worker takes over when that does not work out. */
    suspend fun save(ctx: Context, api: Api, id: String, text: String): Outcome {
        val app = ctx.applicationContext
        val op = op(id, text, System.currentTimeMillis())
        return BackgroundSends.save(app, api, op)
    }
}

/** Text typed into the sheet but not saved: it is there again when the sheet opens next. */
class CaptureDraft(ctx: Context) {
    private val prefs = ctx.getSharedPreferences("capture", Context.MODE_PRIVATE)

    var text: String
        get() = prefs.getString("draft", null).orEmpty()
        set(v) = prefs.edit().apply { if (v.isBlank()) remove("draft") else putString("draft", v) }.apply()
}

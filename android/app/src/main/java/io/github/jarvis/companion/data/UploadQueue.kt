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
import androidx.work.workDataOf
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.share.StagedFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit

/** One file of an [UploadJob]; [path] is relative to the uploads folder (app-private filesDir, not cacheDir). */
data class UploadFile(val path: String, val name: String, val mime: String)

/** A photo / document / paperwork scan / voice memo waiting for a connection. [id] is the server's `client_id`. */
data class UploadJob(val id: String, val kind: String, val files: List<UploadFile>, val text: String, val ts: Long, val failed: Boolean = false) {
    companion object {
        const val PHOTO = "upload.photo"
        const val DOCUMENT = "upload.document"
        const val PAPERWORK = "upload.paperwork"
        const val VOICE = "upload.voice"
    }
}

/** Pure rules of the upload queue (unit-tested). */
object UploadLogic {
    enum class Outcome { DONE, RETRY, FAILED }

    /** Connection trouble and 408/429/5xx are retried with backoff; any other refusal (4xx) parks the job for Retry / Discard. */
    fun outcome(e: Throwable?): Outcome = when {
        e == null -> Outcome.DONE
        OfflineLogic.isOffline(e) -> Outcome.RETRY
        e is ApiException -> if (e.code == 429 || e.code >= 500) Outcome.RETRY else Outcome.FAILED
        e is java.io.IOException -> Outcome.RETRY
        else -> Outcome.FAILED
    }

    sealed interface VoicePlan {
        /** On-device speech-to-text worked: only the text is queued (a normal chat message, a few bytes). */
        data class Text(val text: String) : VoicePlan

        /** No transcript: the audio is queued and the server transcribes it. */
        data object Audio : VoicePlan
    }

    fun voicePlan(transcript: String?): VoicePlan = transcript?.trim()?.takeIf { it.isNotEmpty() }?.let { VoicePlan.Text(it) } ?: VoicePlan.Audio

    /** Safe file name inside the uploads folder (never a path from outside). */
    fun safeName(id: String, name: String): String = id + "_" + name.substringAfterLast('/').replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)

    fun label(job: UploadJob): String = job.files.joinToString(", ") { it.name }.let(OutboxLogic::preview).ifBlank { job.kind }

    fun toJson(j: UploadJob): JSONObject = JSONObject().put("id", j.id).put("kind", j.kind).put("text", j.text).put("ts", j.ts).put("failed", j.failed)
        .put("files", JSONArray().also { a -> j.files.forEach { a.put(JSONObject().put("path", it.path).put("name", it.name).put("mime", it.mime)) } })

    fun fromJson(o: JSONObject): UploadJob {
        val a = o.optJSONArray("files") ?: JSONArray()
        val files = (0 until a.length()).map { a.getJSONObject(it).let { f -> UploadFile(f.getString("path"), f.getString("name"), f.optString("mime")) } }
        return UploadJob(o.getString("id"), o.getString("kind"), files, o.optString("text"), o.optLong("ts"), o.optBoolean("failed"))
    }
}

/** The persisted list of upload jobs (JSON file; the files themselves sit beside it). */
class UploadIndex(private val file: File) {
    private var jobs: MutableList<UploadJob>? = null

    @Synchronized fun all(): List<UploadJob> = load().toList()

    @Synchronized fun get(id: String): UploadJob? = load().firstOrNull { it.id == id }

    @Synchronized fun add(job: UploadJob) { if (load().none { it.id == job.id }) { load().add(job); save() } }

    @Synchronized fun remove(id: String): UploadJob? = load().firstOrNull { it.id == id }?.also { load().remove(it); save() }

    @Synchronized fun setFailed(id: String, failed: Boolean) {
        val l = load()
        val i = l.indexOfFirst { it.id == id }
        if (i >= 0 && l[i].failed != failed) { l[i] = l[i].copy(failed = failed); save() }
    }

    private fun load(): MutableList<UploadJob> = jobs ?: run {
        val l = mutableListOf<UploadJob>()
        runCatching { if (file.exists()) JSONArray(file.readText()).let { a -> for (i in 0 until a.length()) l += UploadLogic.fromJson(a.getJSONObject(i)) } }
        jobs = l
        l
    }

    private fun save() {
        val a = JSONArray()
        load().forEach { a.put(UploadLogic.toJson(it)) }
        writeAtomic(file, a.toString())
    }
}

/**
 * Durable uploads: the files are copied into app-private storage and sent by WorkManager (needs a connection,
 * exponential backoff, survives app kill and reboot). The job id is the server's `client_id` (`client_msg_id` for
 * `/upload`, `client_id` for `/paperwork/scan`), so a retry after a half-failed send never adds twice.
 */
class UploadQueue private constructor(private val ctx: Context) : OutboxSource {
    private val dir = File(ctx.filesDir, "uploads").also { it.mkdirs() }
    val index = UploadIndex(File(dir, "index.json"))
    override val name = "upload"

    /** Copy [files] (name, mime, source) into the uploads folder and queue them. The sources are left alone. */
    fun enqueue(kind: String, files: List<StagedFile>, text: String = ""): UploadJob {
        val id = OfflineLogic.newId()
        val copies = files.map { f ->
            val rel = UploadLogic.safeName(id, f.name)
            f.file.copyTo(File(dir, rel), overwrite = true)
            UploadFile(rel, f.name, f.mime)
        }
        val job = UploadJob(id, kind, copies, text, System.currentTimeMillis())
        index.add(job)
        schedule(job.id)
        return job
    }

    fun enqueueFiles(kind: String, files: List<File>, mime: (File) -> String): UploadJob =
        enqueue(kind, files.map { StagedFile(it, it.name, mime(it), it.length()) })

    /** Re-arm work for every job that has none (after an update / data restore); KEEP leaves running work alone. */
    fun resume() = index.all().filter { !it.failed }.forEach { schedule(it.id) }

    private fun schedule(id: String) {
        val req = OneTimeWorkRequestBuilder<UploadWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
            .setInputData(workDataOf(UploadWorker.ID to id))
            .build()
        WorkManager.getInstance(ctx).enqueueUniqueWork("upload-$id", ExistingWorkPolicy.KEEP, req)
    }

    fun file(f: UploadFile) = File(dir, f.path)

    fun finish(id: String) {
        index.remove(id)?.files?.forEach { File(dir, it.path).delete() }
    }

    /** Unpair: cancel and forget every queued upload. */
    fun clearAll() = index.all().forEach { discard(it.id) }

    override fun items() = index.all().map { OutboxItem(name, it.id, it.kind, UploadLogic.label(it), it.ts, it.failed) }

    override fun retry(id: String) {
        index.setFailed(id, false)
        WorkManager.getInstance(ctx).cancelUniqueWork("upload-$id")
        schedule(id)
    }

    override fun discard(id: String) {
        WorkManager.getInstance(ctx).cancelUniqueWork("upload-$id")
        finish(id)
    }

    companion object {
        @Volatile private var instance: UploadQueue? = null
        fun get(ctx: Context) = instance ?: synchronized(this) { instance ?: UploadQueue(ctx.applicationContext).also { instance = it } }
    }
}

class UploadWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val q = UploadQueue.get(applicationContext)
        val id = inputData.getString(ID) ?: return Result.failure()
        val job = q.index.get(id) ?: return Result.success() // discarded meanwhile
        val api = Uploader.api(applicationContext) ?: return Result.retry()
        val files = job.files.map { f -> q.file(f).let { StagedFile(it, f.name, f.mime, it.length()) } }
        if (files.any { !it.file.exists() }) { q.finish(id); return Result.success() }
        val err = try {
            when (job.kind) {
                UploadJob.PAPERWORK -> api.paperworkScanRaw(files.map { it.file }, clientId = job.id)
                else -> api.upload(files, job.text, job.id)
            }
            null
        } catch (e: Exception) {
            e
        }
        return when (UploadLogic.outcome(err)) {
            UploadLogic.Outcome.DONE -> { q.finish(id); Result.success() }
            UploadLogic.Outcome.RETRY -> Result.retry()
            UploadLogic.Outcome.FAILED -> { q.index.setFailed(id, true); Result.failure() }
        }
    }

    companion object {
        const val ID = "id"
    }
}

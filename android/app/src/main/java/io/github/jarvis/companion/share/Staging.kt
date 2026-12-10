package io.github.jarvis.companion.share

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import androidx.core.content.IntentCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.util.UUID

/** A file copied into the app's cache, ready to upload (copying keeps it readable after the share ends). */
data class StagedFile(val file: File, val name: String, val mime: String, val size: Long)

class TooLargeException(val cap: Long) : IOException("Too large for the server (max ${cap / (1024 * 1024)} MB)")

/** Reads share intents and copies shared/picked content into `cache/outbox/`. */
object Staging {
    fun dir(ctx: Context) = File(ctx.cacheDir, "outbox").apply { mkdirs() }

    /** SEND / SEND_MULTIPLE → [ShareRequest] (null when the intent carries nothing usable). */
    fun parse(intent: Intent): ShareRequest? {
        val streams = mutableListOf<Pair<String, String?>>()
        when (intent.action) {
            Intent.ACTION_SEND ->
                IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
                    ?.let { streams += it.toString() to null }
            Intent.ACTION_SEND_MULTIPLE ->
                IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
                    ?.forEach { streams += it.toString() to null }
        }
        intent.clipData?.let { clip ->
            for (i in 0 until clip.itemCount) clip.getItemAt(i).uri?.let { streams += it.toString() to null }
        }
        return ShareParser.parse(
            intent.action, intent.type,
            intent.getStringExtra(Intent.EXTRA_SUBJECT),
            intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString(),
            streams,
        )
    }

    /** Copies every item into the outbox; throws [TooLargeException] when the total exceeds `cap` bytes. */
    suspend fun stage(ctx: Context, items: List<SharedItem>, cap: Long): List<StagedFile> = withContext(Dispatchers.IO) {
        val out = mutableListOf<StagedFile>()
        var total = 0L
        try {
            items.forEachIndexed { i, item ->
                val uri = Uri.parse(item.uri)
                val cr = ctx.contentResolver
                val mime = cr.getType(uri) ?: item.mime?.takeUnless { it.endsWith("/*") } ?: "application/octet-stream"
                val display = runCatching {
                    cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                        if (c.moveToFirst()) c.getString(0) else null
                    }
                }.getOrNull() ?: uri.lastPathSegment?.takeIf { uri.scheme == "file" }
                val name = ShareParser.fileName(display, mime, i)
                val dest = File(dir(ctx), UUID.randomUUID().toString().take(8) + "_" + name.replace('/', '_'))
                out += StagedFile(dest, name, mime, 0)
                val input = cr.openInputStream(uri) ?: throw IOException("Can't read $name")
                input.use { inp ->
                    dest.outputStream().use { o ->
                        val buf = ByteArray(64 * 1024)
                        while (true) {
                            val n = inp.read(buf)
                            if (n < 0) break
                            total += n
                            if (total > cap) throw TooLargeException(cap)
                            o.write(buf, 0, n)
                        }
                    }
                }
                out[out.lastIndex] = StagedFile(dest, name, mime, dest.length())
            }
            out
        } catch (e: Exception) {
            discard(out)
            throw e
        }
    }

    /** An already-local file (voice memo, camera photo) as a staged upload. */
    fun local(file: File, name: String, mime: String) = StagedFile(file, name, mime, file.length())

    fun discard(files: List<StagedFile>) = files.forEach { it.file.delete() }

    /** Drops leftovers from earlier runs (older than a day). */
    fun sweep(ctx: Context) {
        val cutoff = System.currentTimeMillis() - 24 * 3600_000L
        dir(ctx).listFiles()?.filter { it.lastModified() < cutoff }?.forEach { it.delete() }
    }
}

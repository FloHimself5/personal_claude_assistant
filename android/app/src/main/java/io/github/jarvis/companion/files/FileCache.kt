package io.github.jarvis.companion.files

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.webkit.MimeTypeMap
import android.widget.Toast
import androidx.core.content.FileProvider
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/** Downloads for the viewer, kept in `cache/viewer/` (LRU, [CAP] bytes); Android may also clear it. */
object FileCache {
    const val CAP = 100L * 1024 * 1024

    fun dir(ctx: Context) = File(ctx.cacheDir, "viewer").apply { mkdirs() }

    /** Cached copy of `url` (downloaded on a miss); touches the file so recently viewed ones stay. */
    suspend fun get(ctx: Context, api: Api, url: String, name: String, cookie: String? = null): File {
        val f = File(dir(ctx), FileKinds.cacheName(url, name))
        if (f.isFile && f.length() > 0) {
            f.setLastModified(System.currentTimeMillis())
            return f
        }
        api.download(url, f, cookie)
        trim(ctx)
        return f
    }

    /** Cached copy of a library file (`/library/{id}/download`, needs the device token); [id] is the library id. */
    suspend fun getLibrary(ctx: Context, api: Api, id: String, name: String): File {
        KeptFiles.of(ctx).fileFor(id)?.let { return it } // kept offline by the user
        val f = File(dir(ctx), FileKinds.cacheName("/library/$id/download", name))
        if (f.isFile && f.length() > 0) {
            f.setLastModified(System.currentTimeMillis())
            return f
        }
        api.libraryDownload(id, f)
        trim(ctx)
        return f
    }

    /** Cached copy of an expense receipt (`/money/entries/{id}/receipts/{name}`, needs the device token). */
    suspend fun getMoneyReceipt(ctx: Context, api: Api, entryId: String, name: String): File {
        val f = File(dir(ctx), FileKinds.cacheName("/money/$entryId/receipts", name))
        if (f.isFile && f.length() > 0) {
            f.setLastModified(System.currentTimeMillis())
            return f
        }
        api.moneyReceiptDownload(entryId, name, f)
        trim(ctx)
        return f
    }

    /** Cached copy of a contract's shared document (`/contracts/{id}/doc`). */
    suspend fun getContractDoc(ctx: Context, api: Api, id: Int, name: String): File {
        val f = File(dir(ctx), FileKinds.cacheName("/contracts/$id/doc", name))
        if (f.isFile && f.length() > 0) {
            f.setLastModified(System.currentTimeMillis())
            return f
        }
        api.contractDocDownload(id, f)
        trim(ctx)
        return f
    }

    suspend fun trim(ctx: Context) = withContext(Dispatchers.IO) {
        val files = dir(ctx).listFiles()?.filter { it.isFile } ?: return@withContext
        val drop = FileKinds.evict(files.map { Triple(it.name, it.length(), it.lastModified()) }, CAP).toSet()
        files.filter { it.name in drop }.forEach { it.delete() }
    }

    fun mime(name: String, fallback: String? = null): String =
        MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase())
            ?: fallback?.takeUnless { it == "application/octet-stream" } ?: "application/octet-stream"

    /** Opens a local cache file in another app through the FileProvider (read-only grant). */
    fun openExternally(ctx: Context, file: File, name: String, mime: String? = null, chooser: Boolean = true) {
        val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".files", file)
        val intent = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime(name, mime))
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            // a file asked for in the chat opens straight in the default app (no chooser)
            ctx.startActivity(if (chooser) Intent.createChooser(intent, name).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) else intent)
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(ctx, ctx.getString(R.string.no_app_to_open, name), Toast.LENGTH_SHORT).show()
        }
    }

    fun share(ctx: Context, file: File, name: String, mime: String? = null) {
        val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".files", file)
        val intent = Intent(Intent.ACTION_SEND).setType(mime(name, mime)).putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        ctx.startActivity(Intent.createChooser(intent, name).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}

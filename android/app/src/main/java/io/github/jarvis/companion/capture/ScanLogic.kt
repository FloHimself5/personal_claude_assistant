package io.github.jarvis.companion.capture

import io.github.jarvis.companion.data.UploadJob
import io.github.jarvis.companion.share.Destination
import io.github.jarvis.companion.share.ShareParser
import java.io.File
import java.io.IOException

/** What was photographed. The phone has no text recognition, so the owner says which of the two it is. */
enum class ScanKind { RECEIPT, LETTER }

/** Where the scan sheet stands. */
enum class ScanStep { UNPAIRED, CAMERA, ASK, SENDING, WAITING, REFUSED, DONE, NOT_KEPT }

/** One entry of the upload queue: its kind and the chat text that goes along ("" for the paperwork scanner). */
data class ScanUpload(val kind: String, val text: String)

/** Rules of the "Scan" widget (pure, unit tested). */
object ScanLogic {
    /** A photo from last time that was never sorted comes first; otherwise the camera opens. */
    fun start(paired: Boolean, waiting: Int): ScanStep = when {
        waiting > 0 && paired -> ScanStep.ASK
        !paired -> ScanStep.UNPAIRED
        else -> ScanStep.CAMERA
    }

    /**
     * The existing ways in: a receipt is a chat upload that ends in the "add as expense" confirm card, a letter goes to
     * the paperwork scanner. [paperwork] = the server's feature flag (null = not known yet); without the feature the
     * letter goes through the chat, as in the share sheet.
     */
    fun upload(kind: ScanKind, paperwork: Boolean?): ScanUpload = when {
        kind == ScanKind.RECEIPT -> ScanUpload(UploadJob.PHOTO, ShareParser.message(Destination.RECEIPT, "", ""))
        paperwork == false -> ScanUpload(UploadJob.PHOTO, ShareParser.message(Destination.PAPERWORK, "", ""))
        else -> ScanUpload(UploadJob.PAPERWORK, "")
    }

    /** The page of the app where it goes on: the chat (confirm card) or Paperwork (review). */
    fun page(upload: ScanUpload): String = if (upload.kind == UploadJob.PAPERWORK) "paperwork" else "jarvis"

    /** The sheet after "send", from the queue ([job] null = it went through) and whether the server is known to be away. */
    fun after(job: UploadJob?, unreachable: Boolean): ScanStep = when {
        job == null -> ScanStep.DONE
        job.failed -> ScanStep.REFUSED
        unreachable -> ScanStep.WAITING
        else -> ScanStep.SENDING
    }
}

/**
 * Photos that were taken but not sorted yet. They live in the app's private files (not the cache) from the moment the
 * camera hands them over until the upload queue has its own copy, so closing the sheet or a killed app loses nothing.
 */
class PendingScan(private val dir: File) {
    fun pages(): List<File> = dir.listFiles { f -> f.isFile && f.extension == "jpg" }.orEmpty().sortedBy { it.name }

    /** Takes the pages over from the camera's temp files; all or none. */
    fun keep(pages: List<File>, now: Long) {
        if (!dir.isDirectory && !dir.mkdirs()) throw IOException("no folder for the scan")
        val done = mutableListOf<File>()
        try {
            pages.forEachIndexed { i, p ->
                val part = File(dir, "$now-%02d.part".format(i))
                p.copyTo(part, overwrite = true)
                done += part
            }
            done.forEach { if (!it.renameTo(File(dir, it.nameWithoutExtension + ".jpg"))) throw IOException("cannot keep the scan") }
        } catch (e: IOException) {
            done.forEach { it.delete() }
            throw e
        }
        pages.forEach { it.delete() }
    }

    fun clear() = dir.listFiles().orEmpty().forEach { it.delete() }
}

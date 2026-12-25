package io.github.jarvis.companion.data

import org.json.JSONObject
import java.io.File

/**
 * Replies the user changed but did not send yet, by mail id. Mail content is never kept on the phone (see
 * [OfflineCacheRules]); these are the user's own words, so they are kept, but only sealed with a Keystore key ([box]), and
 * dropped as soon as the reply is sent or discarded. The mail itself, its summary and untouched drafts are not stored.
 */
class MailDraftStore(private val file: File, private val box: TextBox) {
    private var drafts: Map<Int, MailDraft>? = null

    @Synchronized
    fun all(): Map<Int, MailDraft> = drafts ?: read().also { drafts = it }

    @Synchronized
    fun put(mailId: Int, d: MailDraft) {
        if (all()[mailId] != d) write(all() + (mailId to d))
    }

    @Synchronized
    fun remove(mailId: Int) {
        if (mailId in all()) write(all() - mailId)
    }

    @Synchronized
    fun clear() = write(emptyMap())

    private fun write(new: Map<Int, MailDraft>) {
        drafts = new
        if (new.isEmpty()) {
            file.delete()
            return
        }
        val o = JSONObject()
        new.forEach { (id, d) -> o.put("$id", JSONObject().put("to", d.to).put("subject", d.subject).put("body", d.body)) }
        // no key, no file: the text is never written in plain
        runCatching { box.seal(o.toString()) }.onSuccess { writeAtomic(file, it) }
    }

    private fun read(): Map<Int, MailDraft> = runCatching {
        if (!file.exists()) return emptyMap()
        val o = JSONObject(box.open(file.readText()))
        o.keys().asSequence().associate { it.toInt() to MailLogic.parseDraft(o.getJSONObject(it)) }
    }.getOrDefault(emptyMap())
}

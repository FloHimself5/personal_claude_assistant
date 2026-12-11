package io.github.jarvis.companion.share

/** Where a share goes; decides the text sent along with the files (the server's agent reads it). */
enum class Destination(val label: String) {
    ASK("Ask Jarvis"),
    LIBRARY("Save to library"),
    JOB("Job ad → JobHunt"),
    RECEIPT("Add as expense"),
    LIDL("Lidl receipt"),
    /** Kitchen recipe draft: a link, recipe text or photos → the Recipes tab's review (no chat turn). */
    RECIPE("Save as recipe"),
    /** Paperwork: a letter (PDF or page photos) → read, confirm, file, deadline reminders. */
    PAPERWORK("File letter"),
    /** End-to-end encrypted vault: encrypted on the phone, Jarvis only learns the names (never uploaded plain). */
    VAULT("🔒 To vault"),
}

/** One shared stream: a content URI (string, so this stays plain JVM and unit-testable) and its type. */
data class SharedItem(val uri: String, val mime: String?)

/** What another app handed us: shared text (subject + text) and/or files. */
data class ShareRequest(val text: String, val items: List<SharedItem>) {
    val isEmpty get() = text.isBlank() && items.isEmpty()
}

/** Pure share-intent rules (the Android wrapper in [ShareIntents] only extracts the extras). */
object ShareParser {
    const val ACTION_SEND = "android.intent.action.SEND"
    const val ACTION_SEND_MULTIPLE = "android.intent.action.SEND_MULTIPLE"
    const val MAX_FILES = 10
    /** Chat text of a receipt photo: the model reads it and shows a confirm card before anything is saved. */
    const val RECEIPT_PROMPT = "This is a receipt. Read the total, date, shop and category and propose it as an expense for me to confirm."

    /** Chat fallback of "Save as recipe" (servers without recipe drafts): the agent imports it as a draft. */
    const val RECIPE_PROMPT = "Save this recipe (import it as a draft for me to review)."

    /** Chat fallback of "File letter" (servers without the paperwork page): the agent scans it into a confirm card. */
    const val PAPERWORK_PROMPT = "File this letter: read it with paperwork_scan and show me the confirm card (sender, type, deadlines, amount)."

    /** Shares the paperwork scanner can read: a PDF or page images. */
    fun isScan(item: SharedItem) = isImage(item) || item.mime == "application/pdf"

    /** Image shares a recipe draft can read (photos of a cookbook page or card, screenshots). */
    fun isImage(item: SharedItem) = item.mime?.startsWith("image/") == true

    /** A recipe PDF (cookbook export, printed page, scan) can be shared into "Save as recipe" too. */
    fun isPdf(item: SharedItem) = item.mime?.equals("application/pdf", ignoreCase = true) == true

    /** What "Save as recipe" reads: the first PDF alone, else up to 4 images (pages in order). */
    fun recipeFiles(items: List<SharedItem>): List<SharedItem> =
        items.firstOrNull(::isPdf)?.let { listOf(it) } ?: items.filter(::isImage).take(4)

    /**
     * Lidl receipt: the same confirm card as [RECEIPT_PROMPT], tagged so the kitchen stock can follow. The items go
     * along (`expense_propose` `items`); after Save the server adds them to the stock when the kitchen is on.
     */
    const val LIDL_PROMPT = "This is a Lidl receipt. Read the shop, total, date and every item (name, quantity) and propose it as a groceries expense for me to confirm, passing the items so confirmed purchases also update the kitchen stock. If the kitchen tools are not available, only the expense is made: tell me that."

    /**
     * `action`/`type` of the intent, its subject/text extras and the stream URIs with their per-item types
     * (null type = use the intent's). Returns null when nothing usable was shared.
     */
    fun parse(
        action: String?,
        type: String?,
        subject: String?,
        text: String?,
        streams: List<Pair<String, String?>>,
    ): ShareRequest? {
        if (action != ACTION_SEND && action != ACTION_SEND_MULTIPLE) return null
        val items = streams
            .map { (uri, mime) -> SharedItem(uri, mime ?: type) }
            .filter { it.uri.startsWith("content://") || it.uri.startsWith("file://") }
            .distinctBy { it.uri }
            .take(MAX_FILES)
        val body = listOfNotNull(subject?.trim(), text?.trim())
            .filter { it.isNotEmpty() }
            .distinct()
            // a link shared with its title as subject usually repeats the title inside the text
            .let { parts -> if (parts.size == 2 && parts[1].contains(parts[0])) listOf(parts[1]) else parts }
            .joinToString("\n")
        val r = ShareRequest(body, items)
        return if (r.isEmpty) null else r
    }

    /** The chat text for a destination: the user's note plus the shared text, with the destination's hint. */
    fun message(dest: Destination, note: String, shared: String): String {
        val body = listOf(note.trim(), shared.trim()).filter { it.isNotEmpty() }.joinToString("\n")
        return when (dest) {
            Destination.ASK -> body
            Destination.LIBRARY -> if (body.isEmpty()) "Save this to my library." else "Save this to my library.\n$body"
            Destination.JOB -> if (body.isEmpty()) "Job ad:" else "Job ad: $body"
            Destination.RECEIPT -> RECEIPT_PROMPT + if (body.isEmpty()) "" else "\n$body"
            Destination.LIDL -> LIDL_PROMPT + if (body.isEmpty()) "" else "\n$body"
            Destination.RECIPE -> RECIPE_PROMPT + if (body.isEmpty()) "" else "\n$body"
            Destination.PAPERWORK -> PAPERWORK_PROMPT + if (body.isEmpty()) "" else "\n$body"
            Destination.VAULT -> "" // never sent: the vault screen encrypts the files on the phone
        }
    }

    /**
     * Does this share go to the vault instead of the chat? The "🔒 To vault" choice, or (chat / library) a note that
     * asks for the vault in words ("vault", "Tresor", "geheim speichern"; see [io.github.jarvis.companion.vault.VaultIntent]).
     */
    fun toVault(dest: Destination, note: String, hasFiles: Boolean): Boolean =
        dest == Destination.VAULT ||
            (hasFiles && dest in setOf(Destination.ASK, Destination.LIBRARY) && io.github.jarvis.companion.vault.VaultIntent.wantsVault(note))

    /** A file name for an upload: the provider's display name, else one derived from the type. */
    fun fileName(display: String?, mime: String?, index: Int): String {
        display?.trim()?.takeIf { it.isNotEmpty() }?.let { return it }
        val ext = when {
            mime == null -> "bin"
            mime == "application/pdf" -> "pdf"
            mime == "image/jpeg" -> "jpg"
            mime == "audio/mpeg" -> "mp3"
            mime == "audio/mp4" -> "m4a"
            mime == "text/plain" -> "txt"
            else -> mime.substringAfter('/').substringBefore(';').substringAfterLast('.').substringAfterLast('+')
                .ifEmpty { "bin" }
        }
        return "shared-${index + 1}.$ext"
    }
}

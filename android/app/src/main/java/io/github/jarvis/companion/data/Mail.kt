package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit

/** Mail triage (`/mail*`, `features.mail`, the Post tab): models, parsing and the pure tab logic. */
data class MailUnsubscribe(
    /** `one_click` (server POST after a confirm), `mailto` (prepared mail) or `link` (browser). */
    val kind: String,
    val url: String,
)

data class MailItem(
    val id: Int,
    /** `reply`, `info` or `bulk`. */
    val category: String,
    val reason: String,
    val sender: String,
    val name: String,
    val subject: String,
    /** ISO 8601 (UTC). */
    val date: String,
    val unread: Boolean,
    val summary: String,
    val unsubscribe: MailUnsubscribe?,
)

data class MailSettings(
    val summaries: Boolean = true,
    val unsubscribe: Boolean = true,
    val markReadOnArchive: Boolean = true,
    /** `mail_app`: a reviewed draft opens in the phone's mail app (the server never sends). */
    val sendMode: String = "mail_app",
)

data class MailOverview(val counts: Map<String, Int>, val mails: List<MailItem>, val settings: MailSettings)

data class MailDraft(val to: String, val subject: String, val body: String)

object MailLogic {
    const val REPLY = "reply"
    const val INFO = "info"
    const val BULK = "bulk"
    val CATEGORIES = listOf(REPLY, INFO, BULK)

    /** Back from the editor asks first only when the draft has text the user changed (not empty, not as Jarvis wrote it). */
    fun shouldConfirmDiscard(draft: MailDraft?, original: MailDraft?): Boolean =
        draft != null && (draft.subject.isNotBlank() || draft.body.isNotBlank()) && draft != original

    fun parseItem(o: JSONObject) = MailItem(
        id = o.optInt("id"),
        category = o.optString("category", INFO),
        reason = o.optString("reason"),
        sender = o.optString("sender"),
        name = o.optString("name").ifBlank { o.optString("sender") },
        subject = o.optString("subject"),
        date = o.optString("date"),
        unread = o.optBoolean("unread"),
        summary = o.optString("summary"),
        unsubscribe = o.optJSONObject("unsubscribe")?.let { MailUnsubscribe(it.optString("kind"), it.optString("url")) },
    )

    fun parseItems(a: JSONArray?): List<MailItem> =
        a?.let { (0 until it.length()).mapNotNull { i -> it.optJSONObject(i)?.let(::parseItem) } }.orEmpty()

    fun parseOverview(o: JSONObject): MailOverview {
        val c = o.optJSONObject("counts")
        val s = o.optJSONObject("settings")
        return MailOverview(
            counts = CATEGORIES.associateWith { c?.optInt(it) ?: 0 },
            mails = parseItems(o.optJSONArray("mails")),
            settings = MailSettings(
                summaries = s?.optBoolean("summaries", true) ?: true,
                unsubscribe = s?.optBoolean("unsubscribe", true) ?: true,
                markReadOnArchive = s?.optBoolean("mark_read_on_archive", true) ?: true,
                sendMode = s?.optString("send_mode", "mail_app") ?: "mail_app",
            ),
        )
    }

    fun parseDraft(o: JSONObject) = MailDraft(o.optString("to"), o.optString("subject"), o.optString("body"))

    /** Mails of one section, newest first. */
    /** The mail to answer first from Today ("Reply now"): the newest unread one that needs a reply, else the newest. */
    fun replyNow(mails: List<MailItem>): MailItem? {
        val list = section(mails, REPLY)
        return list.firstOrNull { it.unread } ?: list.firstOrNull()
    }

    fun section(mails: List<MailItem>, category: String): List<MailItem> =
        mails.filter { it.category == category }.sortedByDescending { it.date }

    /** Counts after a local change (archive, done, re-sort), so the segment badges stay right without a reload. */
    fun counts(mails: List<MailItem>): Map<String, Int> = CATEGORIES.associateWith { c -> mails.count { it.category == c } }

    fun without(mails: List<MailItem>, ids: Set<Int>): List<MailItem> = mails.filterNot { it.id in ids }

    fun recategorized(mails: List<MailItem>, id: Int, category: String): List<MailItem> =
        mails.map { if (it.id == id) it.copy(category = category) else it }

    fun withSummary(mails: List<MailItem>, id: Int, summary: String): List<MailItem> =
        mails.map { if (it.id == id) it.copy(summary = summary) else it }

    /** Bulk mail to archive: every bulk mail except the ones the user unticked. */
    fun bulkToArchive(mails: List<MailItem>, kept: Set<Int>): List<Int> =
        mails.filter { it.category == BULK && it.id !in kept }.map { it.id }

    fun toggle(kept: Set<Int>, id: Int): Set<Int> = if (id in kept) kept - id else kept + id

    /** Send stays disabled until the draft was checked ("Ich habe den Entwurf geprüft") and has a recipient and text. */
    fun canSend(reviewed: Boolean, draft: MailDraft?): Boolean =
        reviewed && draft != null && "@" in draft.to && draft.body.isNotBlank() && !hasPlaceholder(draft.body) && !hasPlaceholder(draft.subject)

    private val placeholder = Regex("""\[(NAME|EMAIL|TEL|IBAN|ADRESSE|PLZ|LINK)_\d+]""")

    /** What Jarvis leaves for the user to fill in: [?], [Datum?], [...], [___] (the server checks the same). */
    private val gap = Regex("""\[[^\[\]\n]{0,30}\?+\s*]|\[\s*(?:\.{2,}|…|_{2,}|[xX]{2,})\s*]""")

    fun hasPlaceholder(text: String) = placeholder.containsMatchIn(text) || gap.containsMatchIn(text)

    /** One-click needs a confirm dialog; mailto and link open on the phone straight away. */
    fun needsConfirm(u: MailUnsubscribe?) = u?.kind == "one_click"

    /** List time: "08:41" today, "gestern"/"yesterday" via [yesterday], else the short date. */
    fun timeLabel(iso: String, now: Instant, zone: ZoneId, yesterday: String): String {
        val t = runCatching { Instant.parse(iso) }.getOrNull()
            ?: runCatching { java.time.OffsetDateTime.parse(iso).toInstant() }.getOrNull()
            ?: return ""
        val day = t.atZone(zone).toLocalDate()
        val today = now.atZone(zone).toLocalDate()
        return when (ChronoUnit.DAYS.between(day, today)) {
            0L -> DateTimeFormatter.ofPattern("HH:mm").format(t.atZone(zone))
            1L -> yesterday
            else -> DateTimeFormatter.ofPattern("d.M.").format(t.atZone(zone))
        }
    }

    /** "Ersetzt: NAME 2, TEL 1" line of what was redacted before the Claude call (kinds and counts, never values). */
    fun redactedLine(o: JSONObject?): String {
        if (o == null) return ""
        return o.keys().asSequence().sorted().joinToString(", ") { "$it ${o.optInt(it)}" }
    }
}

package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

data class Button(val label: String, val actionId: String, val url: String)
data class Section(
    val heading: String,
    val lines: List<String>,
    /** brief2 sections: stable key, collapsed by default, and where the facts come from. */
    val key: String = "",
    val collapsed: Boolean = false,
    val why: String = "",
)
/** A number tile on a report card. */
data class CardStat(val label: String, val value: String)
/** A decision row: text, meta line, its own buttons; [done] = the answer (row greyed out). */
data class CardRow(
    val text: String,
    val meta: String = "",
    val buttons: List<Button> = emptyList(),
    val done: String = "",
    /** Small heading of a `list` card row. */
    val group: String = "",
    /** Single Done action, `<kind>.done:<id>` (e.g. `todo.done:12`). */
    val action: String = "",
)
data class Card(
    val title: String,
    val subtitle: String,
    val accent: String,
    val sections: List<Section>,
    val buttons: List<Button>,
    val footer: String,
    /** "" (plain card) | "quiet" (one muted line, tap opens [url]) | "report" (task report card) | "route" (map, see [route]) | "action" (device actions, see [request]). */
    val kind: String = "",
    val header: String = "",
    val chip: String = "",
    val stats: List<CardStat> = emptyList(),
    val rows: List<CardRow> = emptyList(),
    val url: String = "",
    /** `list` cards: rows beyond this many wait behind "show all" (0 = all shown). */
    val collapsedAfter: Int = 0,
    /** Parsed `data` of a `route` card (null for other kinds or when it is unusable). */
    val route: RouteData? = null,
    /** Parsed `data` of an `action` card: device actions for the phone (null otherwise). */
    val request: io.github.jarvis.companion.device.ActionRequest? = null,
) {
    val isQuiet get() = kind == "quiet"
}
/** `job` of a progress notice: one running sub-agent task. */
data class NoticeJob(val id: String, val agent: String, val state: String, val elapsed: Int, val done: Boolean)

/** Notification fields of a message: kind, tier (act_now | for_you | whenever), deep link, title and body. */
data class Notice(
    val kind: String = "",
    val tier: String = "",
    val open: String = "",
    val title: String = "",
    val body: String = "",
    val job: NoticeJob? = null,
    /** Live leave-by (updated in place); null for every other notice. */
    val live: LiveLeave? = null,
    /** The Inbox item this notice is about (`needs_you`): a tap opens it. */
    val inboxId: String = "",
) {
    val present get() = kind.isNotEmpty() || tier.isNotEmpty()
}

fun parseNotice(o: JSONObject): Notice {
    // flat fields (docs) or a nested `notice` object
    val n = o.optJSONObject("notice") ?: o
    val j = n.optJSONObject("job")
    return Notice(
        kind = n.str("kind"), tier = n.str("tier"), open = n.str("open"), title = n.str("title"), body = n.str("body"),
        job = j?.let { NoticeJob(it.str("id"), it.str("agent"), it.str("state"), it.optInt("elapsed"), it.optBoolean("done")) },
        live = LiveRules.parse(n.optJSONObject("live")),
        inboxId = n.str("inbox_id"),
    )
}

/** [autoOpen]: the server asked for this file on the phone; [autoOpenMaxMb] is the size up to which it opens by itself. */
data class FileRef(val name: String, val size: Long, val url: String?, val autoOpen: Boolean = false, val autoOpenMaxMb: Double = 20.0)

data class Message(
    val id: String,
    val role: String,
    val text: String,
    val created: Double,
    val clientMsgId: String? = null,
    val card: Card? = null,
    val actions: List<Button> = emptyList(),
    val actionsOpen: Boolean = false,
    val files: List<FileRef> = emptyList(),
    /** Signed URL of the spoken version of this reply (server TTS), if any. */
    val audioUrl: String? = null,
    val pending: Boolean = false,
    /** Server hint for notifications: alert | job | normal | low (never notifies). */
    val importance: String = "normal",
    /** Notifications v2 fields (empty on older servers/messages). */
    val notice: Notice = Notice(),
    /** Thumbs on this reply: 1, -1 or 0 (none). */
    val rating: Int = 0,
    /** Waiting in the offline queue (shown with a clock). */
    val queued: Boolean = false,
    /** The send failed (server error, not offline): kept with a Retry instead of being dropped. */
    val failed: Boolean = false,
) {
    val isUser get() = role == "user"
    /** Numeric order key; local (unsent) messages sort last. */
    val order: Long get() = id.toLongOrNull() ?: Long.MAX_VALUE
}

data class Status(
    val name: String,
    val version: String,
    val device: String,
    val ready: Boolean,
    val features: Map<String, Boolean> = emptyMap(),
    /** Server's upload cap in bytes (0 = uploads off or an older server). */
    val maxUploadBytes: Long = 0,
    /** Which Jarvis this is when several run on one machine ("" from older servers). */
    val instanceName: String = "",
    /** Its accent colour, `#rrggbb` or "". */
    val instanceColor: String = "",
    /** "admin" or "user" (older servers do not send it: admin, they were single-user). */
    val role: String = "admin",
    /** Name of this instance's admin ("" when unknown); users can ask them for help. */
    val adminName: String = "",
    /** Display name of the person this instance belongs to (`instance.person`; "" from servers that do not send it). */
    val person: String = "",
) {
    /** ARGB of [instanceColor], or null when unset/invalid. */
    val instanceArgb: Long? get() = hexArgb(instanceColor)
}

/** `#rrggbb` -> opaque ARGB (0xFFrrggbb); null for anything else. */
fun hexArgb(hex: String): Long? {
    val m = Regex("#([0-9a-fA-F]{6})").matchEntire(hex.trim()) ?: return null
    return 0xFF000000L or m.groupValues[1].toLong(16)
}

private fun JSONObject.str(key: String) = if (isNull(key)) "" else optString(key, "")

private inline fun <T> JSONArray?.map(f: (JSONObject) -> T): List<T> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it)?.let(f) }

private fun parseButton(o: JSONObject) = Button(o.str("label"), o.str("action_id"), o.str("url"))

fun parseMessage(o: JSONObject): Message = Message(
    id = o.str("id"),
    role = o.str("role"),
    text = o.str("text"),
    created = o.optDouble("created", 0.0),
    clientMsgId = o.str("client_msg_id").ifEmpty { null },
    card = o.optJSONObject("card")?.let { c ->
        Card(
            title = c.str("title"),
            subtitle = c.str("subtitle"),
            accent = c.str("accent").ifEmpty { "default" },
            sections = c.optJSONArray("sections").map { s ->
                val lines = s.optJSONArray("lines")
                Section(
                    s.str("heading"), (0 until (lines?.length() ?: 0)).map { lines!!.optString(it) },
                    key = s.str("key"), collapsed = s.optBoolean("collapsed"), why = s.str("why"),
                )
            },
            buttons = c.optJSONArray("buttons").map(::parseButton),
            footer = c.str("footer"),
            kind = c.str("kind"),
            header = c.str("header"),
            chip = c.str("chip"),
            stats = c.optJSONArray("stats").map { CardStat(it.str("label"), it.str("value")) },
            rows = c.optJSONArray("rows").map { r ->
                CardRow(r.str("text"), r.str("meta"), r.optJSONArray("buttons").map(::parseButton), r.str("done"), r.str("group"), r.str("action"))
            },
            url = c.str("url"),
            collapsedAfter = c.optInt("collapsed_after"),
            route = if (c.str("kind") == "route") parseRoute(c.optJSONObject("data")) else null,
            request = if (c.str("kind") == "action") io.github.jarvis.companion.device.DeviceActions.parse(c.optJSONObject("data")) else null,
        )
    },
    actions = o.optJSONArray("actions").map(::parseButton),
    actionsOpen = o.optBoolean("actions_open", false),
    files = o.optJSONArray("files").map { f -> FileRef(f.str("name"), f.optLong("size"), f.str("url").ifEmpty { null }, f.optBoolean("auto_open"), f.optDouble("auto_open_max_mb", 20.0)) },
    audioUrl = o.optJSONObject("audio")?.str("url")?.ifEmpty { null },
    importance = o.str("importance").ifEmpty { "normal" },
    notice = parseNotice(o),
    rating = o.optInt("rating", 0),
)

fun parseStatus(o: JSONObject) =
    Status(
        o.str("name"), o.str("version"), o.str("device"), o.optBoolean("ready", false),
        o.optJSONObject("features")?.let { f -> f.keys().asSequence().associateWith { f.optBoolean(it) } } ?: emptyMap(),
        o.optLong("max_upload_bytes", 0),
        o.optJSONObject("instance")?.str("name").orEmpty(),
        o.optJSONObject("instance")?.str("color").orEmpty(),
        o.str("role").ifEmpty { "admin" },
        o.str("admin_name"),
        o.optJSONObject("instance")?.str("person").orEmpty(),
    )

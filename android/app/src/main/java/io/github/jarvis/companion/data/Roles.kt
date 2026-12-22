package io.github.jarvis.companion.data

import org.json.JSONObject

/** Role gating for the admin/user split (`role` in `/status`, see docs/instances.md "Roles"). */
object Roles {
    const val ADMIN = "admin"
    const val USER = "user"

    fun isAdmin(role: String?) = role.isNullOrEmpty() || role == ADMIN

    /** The "System" group on More (admin only). Ids map to dashboard pages or chat commands;
     * an entry that sets something off asks first ([confirm]). */
    enum class SystemEntry(val id: String, val dashboardPath: String? = null, val command: String? = null, val page: String? = null, val confirm: Boolean = false) {
        INSTANCES("instances", dashboardPath = "/instances"),
        NIGHT("night", command = "/night status"),
        NIGHT_START("night_start", command = "/night start", confirm = true),
        ERRORS("errors", command = "/errors"),
        USAGE("usage", dashboardPath = "/"),
        UPDATES("updates", page = "update"),
    }

    fun systemEntries(role: String?): List<SystemEntry> = if (isAdmin(role)) SystemEntry.entries else emptyList()

    /** Tool ids only the admin sees (their pages are admin-only on the server). */
    val ADMIN_TOOLS = setOf("dashboard", "agents")

    /** "Get help from <admin>" on Help & info: only for users who know their admin. */
    fun canAskAdmin(role: String?, adminName: String) = !isAdmin(role) && adminName.isNotBlank()

    /** Status-only text for `/tell <admin>`: no chat content, only versions and connection state. */
    fun helpTell(adminName: String, person: String, app: String, server: String, online: Boolean): String =
        "/tell ${adminName.trim()} " + (if (person.isBlank()) "" else person.trim() + " asks for help. ") +
            "App $app, server ${server.ifBlank { "?" }}, " + if (online) "connected." else "not connected."
}

/** The "Get help" sheet: topics (sent as these English keys, the server validates the same list) and checks. */
object HelpRequest {
    val TOPICS = listOf("App", "Kitchen", "Money", "Learning", "Lidl", "Calendar", "Other")
    const val MAX_TEXT = 1000

    /** Text as it will be sent (whitespace folded), or null when empty or too long. */
    fun cleanText(text: String): String? {
        val t = text.trim().replace(Regex("\\s+"), " ")
        return if (t.isEmpty() || t.length > MAX_TEXT) null else t
    }

    fun canSend(text: String, topic: String) = topic in TOPICS && cleanText(text) != null

    fun body(topic: String, text: String): JSONObject =
        JSONObject().put("topic", topic).put("text", cleanText(text) ?: "")
}

/** Quiet hours and digest times (`/app/notifications`). [quiet] is "HH:MM-HH:MM" or "" (off). */
data class QuietPrefs(val quiet: String = "", val digests: List<String> = emptyList())

object QuietLogic {
    private val HHMM = Regex("([01]?\\d|2[0-3]):([0-5]\\d)")

    /** "9:5" is invalid, "9:05" -> "09:05"; null when not a time. */
    fun time(text: String): String? {
        val m = HHMM.matchEntire(text.trim()) ?: return null
        return "%02d:%s".format(m.groupValues[1].toInt(), m.groupValues[2])
    }

    /** A window from two times ("" and "" = off); null when only one is given or one is invalid. */
    fun window(start: String, end: String): String? {
        if (start.isBlank() && end.isBlank()) return ""
        val a = time(start) ?: return null
        val b = time(end) ?: return null
        return "$a-$b"
    }

    fun split(quiet: String): Pair<String, String> =
        quiet.substringBefore('-', "") to quiet.substringAfter('-', "")

    /** Comma/space separated times -> sorted unique list (max 6); null when any is invalid. */
    fun digests(text: String): List<String>? {
        val parts = text.split(',', ' ', ';').map { it.trim() }.filter { it.isNotEmpty() }
        if (parts.size > 6) return null
        val out = parts.map { time(it) ?: return null }
        return out.distinct().sorted()
    }

    fun parse(o: JSONObject): QuietPrefs {
        val arr = o.optJSONArray("digests")
        return QuietPrefs(o.optString("quiet", ""), (0 until (arr?.length() ?: 0)).map { arr!!.getString(it) })
    }

    fun body(p: QuietPrefs): JSONObject = JSONObject().put("quiet", p.quiet).put("digests", org.json.JSONArray(p.digests))
}

/** One row of the admin's Server tab. */
data class ServerRow(
    val name: String,
    val person: String,
    val role: String,
    val up: Boolean,
    val enabled: Boolean,
    val version: String,
    val issues: Int,
    val appVersions: List<String>,
) {
    val title: String get() = person.ifBlank { name }
}

data class ServerOverview(val issues: Int, val rows: List<ServerRow>)

object ServerLogic {
    fun parse(o: JSONObject): ServerOverview {
        val arr = o.optJSONArray("instances")
        val rows = (0 until (arr?.length() ?: 0)).map { i ->
            val r = arr!!.getJSONObject(i)
            val apps = r.optJSONArray("app_versions")
            ServerRow(
                r.optString("name"), r.optString("person"), r.optString("role"), r.optBoolean("up"), r.optBoolean("enabled", true),
                r.optString("version"), r.optInt("issues"), (0 until (apps?.length() ?: 0)).map { apps!!.optString(it) },
            )
        }
        return ServerOverview(o.optInt("issues", rows.sumOf { it.issues }), rows)
    }
}

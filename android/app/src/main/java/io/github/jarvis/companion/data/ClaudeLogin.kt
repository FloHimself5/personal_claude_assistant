package io.github.jarvis.companion.data

import org.json.JSONObject

/**
 * Claude login on the server (R09, admin only, `GET /admin/claude`): the status line and a running
 * URL + code login. The server never sends the code or a token back; neither does this model keep one.
 */
data class ClaudeLogin(
    val line: String = "",
    val loggedIn: Boolean? = null,
    val method: String = "",
    val needsLogin: Boolean = false,
    val tokenStored: Boolean = false,
    /** idle | waiting_code | verifying | done | failed */
    val flowState: String = "idle",
    /** The sign-in page to open while [flowState] is waiting_code. */
    val url: String = "",
    val error: String = "",
    /** "HH:MM" of the last check (from `status.checked_at`, the server's local time); "" = not checked yet. */
    val checkedHhMm: String = "",
) {
    val waitingForCode: Boolean get() = flowState == "waiting_code" && url.isNotBlank()
}

object ClaudeLoginLogic {
    fun parse(o: JSONObject): ClaudeLogin {
        val st = o.optJSONObject("status")
        val flow = o.optJSONObject("flow")
        val li = st?.opt("logged_in")
        return ClaudeLogin(
            line = o.optString("line"),
            loggedIn = li as? Boolean,
            method = st?.optString("method").orEmpty(),
            needsLogin = o.optBoolean("needs_login"),
            tokenStored = o.optBoolean("token_stored"),
            flowState = flow?.optString("state")?.ifBlank { null } ?: "idle",
            url = flow?.optString("url").orEmpty().takeIf { it.startsWith("https://") }.orEmpty(),
            error = flow?.optString("error").orEmpty(),
            checkedHhMm = hhmm(st?.optString("checked_at").orEmpty()),
        )
    }

    /** "2026-12-11T14:05:09+01:00" -> "14:05"; anything else -> "". */
    fun hhmm(iso: String): String {
        val m = Regex("""T(\d{2}):(\d{2})""").find(iso) ?: return ""
        return "${m.groupValues[1]}:${m.groupValues[2]}"
    }

    /** Only the subscription token from `claude setup-token`; an API key is refused before it leaves the phone. */
    fun isApiKey(text: String): Boolean = text.trim().let { it.startsWith("sk-ant-api") || it.startsWith("sk-ant-admin") }

    fun clean(text: String): String = text.trim()
}

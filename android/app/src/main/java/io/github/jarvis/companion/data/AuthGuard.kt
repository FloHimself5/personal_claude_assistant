package io.github.jarvis.companion.data

/** What the dashboard WebView should do after a sign-in loss. */
enum class AuthDecision { IGNORE, SIGN_IN, GIVE_UP }

/**
 * Detects dashboard sign-in loss and rate-limits silent re-sign-ins (pure, unit-tested): a burst of 401s
 * (page + several HTMX panels) counts once ([debounceMs]); at most [maxAttempts] per [windowMs], then give up
 * so the UI can show a "Sign in again" button instead of looping.
 */
class AuthGuard(
    private val maxAttempts: Int = 3,
    private val windowMs: Long = 5 * 60_000L,
    private val debounceMs: Long = 4_000L,
) {
    private val attempts = ArrayDeque<Long>()

    fun onAuthLoss(nowMs: Long): AuthDecision {
        attempts.lastOrNull()?.let { if (nowMs - it < debounceMs) return AuthDecision.IGNORE }
        while (attempts.isNotEmpty() && nowMs - attempts.first() >= windowMs) attempts.removeFirst()
        if (attempts.size >= maxAttempts) return AuthDecision.GIVE_UP
        attempts.addLast(nowMs)
        return AuthDecision.SIGN_IN
    }

    /** The user pressed "Sign in again": start counting afresh. */
    fun reset() = attempts.clear()

    companion object {
        const val MARKER_JS = "(function(){var m=document.querySelector('meta[name=\"jarvis-auth\"]');return m?m.content:''})()"

        /** A same-origin response (page, HTMX/XHR, SSE) that says the dashboard session is gone. */
        fun isAuthLoss(base: String, url: String, status: Int, headers: Map<String, String>?): Boolean {
            if (!DashboardLinks.sameOrigin(base, url)) return false
            if (status == 401) return true
            return headers?.entries?.any { it.key.equals("x-auth-required", true) } == true
        }

        /** Result of [MARKER_JS] via evaluateJavascript (a JSON string literal): the server's sign-in page. */
        fun isSignInMarker(jsResult: String?): Boolean = jsResult?.trim()?.trim('"') == "required"
    }
}

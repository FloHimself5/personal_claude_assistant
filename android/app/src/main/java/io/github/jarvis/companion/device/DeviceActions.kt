package io.github.jarvis.companion.device

import org.json.JSONArray
import org.json.JSONObject

/**
 * A device action the server hands to the phone in an `action` card (`card.data.actions`, see docs/app-api.md):
 * small, generic, extendable (later: open an app, hand over navigation). Pure Kotlin so the payload rules are unit tested.
 */
sealed interface DeviceAction {
    /** One line for the chat and the notification, e.g. "⏱ 10 min · pasta · ends 18:42". */
    val summary: String

    data class Timer(val seconds: Int, val label: String, override val summary: String) : DeviceAction

    /** [days] are `java.util.Calendar` weekday numbers (SUNDAY = 1 … SATURDAY = 7); empty = once. */
    data class Alarm(val hour: Int, val minute: Int, val days: List<Int>, val label: String, override val summary: String) : DeviceAction

    /** Open a whitelisted app ([app] = its key, [packageName] from our own whitelist), optionally on a [uri] deep link. */
    data class OpenApp(val app: String, val packageName: String, val uri: String?, override val summary: String) : DeviceAction
}

/** What an `action` card asks for: [auto] = run at once, else show a button ([confirmLabel]) and wait for the tap. */
data class ActionRequest(val actions: List<DeviceAction>, val auto: Boolean, val confirmLabel: String)

object DeviceActions {
    const val MAX_TIMER_S = 24 * 3600

    /** `AlarmClock` extras by name, kept as strings so this stays unit-testable (the constants are inlined by javac). */
    const val ACTION_SET_TIMER = "android.intent.action.SET_TIMER"
    const val ACTION_SET_ALARM = "android.intent.action.SET_ALARM"
    const val EXTRA_LENGTH = "android.intent.extra.alarm.LENGTH"
    const val EXTRA_MESSAGE = "android.intent.extra.alarm.MESSAGE"
    const val EXTRA_SKIP_UI = "android.intent.extra.alarm.SKIP_UI"
    const val EXTRA_HOUR = "android.intent.extra.alarm.HOUR"
    const val EXTRA_MINUTES = "android.intent.extra.alarm.MINUTES"
    const val EXTRA_DAYS = "android.intent.extra.alarm.DAYS"

    /** Apps `open_app` may start (key -> package); the server's own package field is never trusted. */
    val APP_WHITELIST = mapOf("spotify" to "com.spotify.music")
    const val ACTION_VIEW = "android.intent.action.VIEW"
    const val EXTRA_PACKAGE = "package"
    const val EXTRA_DATA = "data"
    private val SPOTIFY_URI = Regex("^spotify:(track|album|artist|playlist|show|episode):[A-Za-z0-9]+$")

    private val DAY_NUMBERS = mapOf("sun" to 1, "mon" to 2, "tue" to 3, "wed" to 4, "thu" to 5, "fri" to 6, "sat" to 7)

    /** The request in a card's `data` object; null when it carries nothing usable. Bad single actions are dropped. */
    fun parse(data: JSONObject?): ActionRequest? {
        val arr = data?.optJSONArray("actions") ?: return null
        val actions = (0 until arr.length()).mapNotNull { arr.optJSONObject(it)?.let(::parseOne) }
        if (actions.isEmpty()) return null
        return ActionRequest(actions, data.optBoolean("auto", true), data.optString("confirm_label", "").ifBlank { "Do it" })
    }

    fun parseOne(o: JSONObject): DeviceAction? = when (o.optString("type")) {
        "set_timer" -> {
            val s = o.optInt("seconds", 0)
            if (s in 1..MAX_TIMER_S) DeviceAction.Timer(s, o.optString("label", ""), summary(o, "⏱ ${s / 60} min")) else null
        }
        "set_alarm" -> {
            val h = o.optInt("hour", -1)
            val m = o.optInt("minute", -1)
            if (h in 0..23 && m in 0..59) {
                val days = o.optJSONArray("days").strings().mapNotNull { DAY_NUMBERS[it.lowercase().take(3)] }.distinct()
                DeviceAction.Alarm(h, m, days, o.optString("label", ""), summary(o, "⏰ %02d:%02d".format(h, m)))
            } else null
        }
        "open_app" -> {
            val key = o.optString("app", "").lowercase()
            val pkg = APP_WHITELIST[key]
            val uri = o.optString("uri", "").takeIf { it.isNotBlank() }
            if (pkg == null || (uri != null && !(key == "spotify" && SPOTIFY_URI.matches(uri)))) null
            else DeviceAction.OpenApp(key, pkg, uri, summary(o, "Open ${key.replaceFirstChar { it.uppercase() }}"))
        }
        else -> null // unknown type (a newer server): ignore, never crash
    }

    private fun summary(o: JSONObject, fallback: String) = o.optString("summary", "").ifBlank { fallback }

    private fun JSONArray?.strings(): List<String> = if (this == null) emptyList() else (0 until length()).map { optString(it) }

    /** Intent action + extras that run [a] through the clock app; skips its UI (needs `SET_ALARM`). */
    fun intentSpec(a: DeviceAction): Pair<String, Map<String, Any>> = when (a) {
        is DeviceAction.Timer -> ACTION_SET_TIMER to buildMap<String, Any> {
            put(EXTRA_LENGTH, a.seconds)
            if (a.label.isNotBlank()) put(EXTRA_MESSAGE, a.label)
            put(EXTRA_SKIP_UI, true)
        }
        is DeviceAction.Alarm -> ACTION_SET_ALARM to buildMap<String, Any> {
            put(EXTRA_HOUR, a.hour)
            put(EXTRA_MINUTES, a.minute)
            if (a.label.isNotBlank()) put(EXTRA_MESSAGE, a.label)
            if (a.days.isNotEmpty()) put(EXTRA_DAYS, ArrayList(a.days))
            put(EXTRA_SKIP_UI, true)
        }
        // with a uri: ACTION_VIEW restricted to the app's package; without: the runner uses the launch intent
        is DeviceAction.OpenApp -> (if (a.uri != null) ACTION_VIEW else "") to buildMap<String, Any> {
            put(EXTRA_PACKAGE, a.packageName)
            if (a.uri != null) put(EXTRA_DATA, a.uri)
        }
    }

    /** Whether a message is still worth acting on: an old card replayed from history must never ring a timer. */
    fun fresh(createdSeconds: Double, nowMillis: Long, maxAgeSeconds: Int = 120): Boolean =
        nowMillis / 1000.0 - createdSeconds in -30.0..maxAgeSeconds.toDouble()
}

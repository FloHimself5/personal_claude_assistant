package io.github.jarvis.companion.car

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/** The big-button actions of the Drive screen. [prompt] is what gets sent to Jarvis (null = start voice input). */
enum class DriveAction(val prompt: String?, val promptRes: Int? = null) {
    TALK(null),
    NAVIGATE_HOME("Route home now: how long it takes and the first turn, in one short sentence.", io.github.jarvis.companion.R.string.drive_prompt_home),
    NEXT_ROUTE("Route to my next appointment: when to leave and how long it takes, in one short sentence.", io.github.jarvis.companion.R.string.drive_prompt_next),
    READ_LAST("Read my last message to me in one or two short sentences.", io.github.jarvis.companion.R.string.drive_prompt_read),
}

/** Pure rules for driving mode (unit-tested). */
object DriveLogic {
    /** Car Bluetooth event kinds (`CarEventKind.wire`) to driving on/off; anything else is null. */
    fun drivingFor(kind: String): Boolean? = when (kind) {
        "connected" -> true
        "disconnected" -> false
        else -> null
    }

    /** Body of `POST /api/v1/context/driving`. */
    fun body(on: Boolean) = """{"on":$on}"""

    /** Replies are read aloud while driving when "read replies aloud" is on and the app shows the drive screen. */
    fun speakReply(ttsOn: Boolean, driving: Boolean, screenOpen: Boolean, alreadyPlayed: Boolean) =
        ttsOn && driving && screenOpen && !alreadyPlayed
}

/** Local driving state: set by the car receiver, read by the UI. [screen] = the Drive screen is showing. */
object DriveMode {
    private var prefs: android.content.SharedPreferences? = null
    var on by mutableStateOf(false); private set
    var screen by mutableStateOf(false)

    @Synchronized
    fun init(ctx: Context) {
        if (prefs != null) return
        val p = ctx.applicationContext.getSharedPreferences("drive", Context.MODE_PRIVATE)
        prefs = p
        on = p.getBoolean("on", false)
    }

    fun set(ctx: Context, value: Boolean) {
        init(ctx)
        on = value
        if (!value) screen = false
        prefs?.edit()?.putBoolean("on", value)?.apply()
    }
}

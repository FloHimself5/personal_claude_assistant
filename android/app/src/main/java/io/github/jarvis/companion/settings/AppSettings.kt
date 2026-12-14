package io.github.jarvis.companion.settings

import android.content.Context
import io.github.jarvis.companion.health.WorkoutWriter
import io.github.jarvis.companion.ui.AccentChoice
import io.github.jarvis.companion.ui.AppLocale
import io.github.jarvis.companion.ui.Appearance
import io.github.jarvis.companion.ui.MapTiles
import io.github.jarvis.companion.ui.ThemeMode
import io.github.jarvis.companion.voice.SpokenSettings
import org.json.JSONArray
import org.json.JSONObject

/** One app setting Jarvis may change from chat: a switch or one of fixed [choices]. */
data class AppSettingSpec(val key: String, val choices: List<String> = emptyList()) {
    val isBool get() = choices.isEmpty()
}

/** Reads and writes the real preferences; a map in unit tests. */
interface SettingsBackend {
    fun get(key: String): Any?
    fun set(key: String, value: Any)
}

/**
 * The phone side of the server's `settings.set` / `settings.get` commands (usersettings/catalog.py, side "app").
 * Only keys on [ALLOW] are touched and only with a value from their schema; everything else is refused in the
 * ack (`{ok:false, error}`), so the server can never write an arbitrary preference. Pure (unit tested).
 */
object AppSettings {
    val ALLOW: Map<String, AppSettingSpec> = listOf(
        AppSettingSpec("voice.autoplay"),
        AppSettingSpec("wake.brief"),
        AppSettingSpec("theme.mode", listOf("system", "light", "dark")),
        AppSettingSpec("theme.accent", listOf("instance", "blue", "pink", "green", "purple", "orange", "teal")),
        AppSettingSpec("map.style", listOf("auto", "osm", "classic", "dark", "hot", "topo")),
        AppSettingSpec("app.language", listOf("en", "de")),
        AppSettingSpec("updates.notify"),
        AppSettingSpec("health.write_workouts"),
        AppSettingSpec("ring.allow_others"),
    ).associateBy { it.key }

    /** The cleaned value for [key], or null when the key or value is not allowed. */
    fun validate(key: String, raw: Any?): Any? {
        val spec = ALLOW[key] ?: return null
        if (spec.isBool) return raw as? Boolean ?: when (raw?.toString()?.lowercase()) {
            "true", "on" -> true
            "false", "off" -> false
            else -> null
        }
        return raw?.toString()?.lowercase()?.takeIf { it in spec.choices }
    }

    /** `settings.set` payload `{key, value}` -> ack `{ok, key, value, old}`. */
    fun set(payload: JSONObject, backend: SettingsBackend): JSONObject {
        val key = payload.optString("key")
        if (key !in ALLOW) return error("setting not allowed: $key")
        val value = validate(key, payload.opt("value")) ?: return error("bad value for $key")
        val old = backend.get(key)
        return try {
            backend.set(key, value)
            JSONObject().put("ok", true).put("key", key).put("value", backend.get(key) ?: value).put("old", old ?: JSONObject.NULL)
        } catch (e: Exception) {
            error(e.message ?: "could not apply $key")
        }
    }

    /** `settings.get` payload `{keys: [...]}` (empty = all) -> `{ok, values}`; unknown keys are left out. */
    fun get(payload: JSONObject, backend: SettingsBackend): JSONObject {
        val want = payload.optJSONArray("keys")?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty()
        val values = JSONObject()
        (want.ifEmpty { ALLOW.keys.toList() }).filter { it in ALLOW }.forEach { k -> values.put(k, backend.get(k) ?: JSONObject.NULL) }
        return JSONObject().put("ok", true).put("values", values)
    }

    fun keys(): JSONArray = JSONArray(ALLOW.keys.toList())

    private fun error(msg: String) = JSONObject().put("ok", false).put("error", msg)
}

/** The real preferences behind [AppSettings.ALLOW] (SharedPreferences through the app's own settings objects). */
class PrefsBackend(private val ctx: Context) : SettingsBackend {
    private val app = ctx.applicationContext

    override fun get(key: String): Any? = when (key) {
        "voice.autoplay" -> SpokenSettings.get(app).autoPlay.value
        "wake.brief" -> io.github.jarvis.companion.briefing.WakeSettings.get(app).enabled
        "theme.mode" -> { Appearance.init(app); Appearance.mode.id }
        "theme.accent" -> { Appearance.init(app); Appearance.choice }
        "map.style" -> { Appearance.init(app); Appearance.mapStyle.id }
        "app.language" -> AppLocale.current(app)
        "updates.notify" -> app.getSharedPreferences("updates", Context.MODE_PRIVATE).getBoolean("notify", false)
        "health.write_workouts" -> WorkoutWriter.enabled(app)
        "ring.allow_others" -> app.getSharedPreferences("ring", Context.MODE_PRIVATE).getBoolean("ring.allow_others", false)
        else -> null
    }

    override fun set(key: String, value: Any) {
        when (key) {
            "voice.autoplay" -> SpokenSettings.get(app).setAutoPlay(value as Boolean)
            "wake.brief" -> io.github.jarvis.companion.briefing.WakeSettings.get(app).enabled = value as Boolean
            "theme.mode" -> { Appearance.init(app); Appearance.chooseMode(ThemeMode.entries.first { it.id == value }) }
            "theme.accent" -> { Appearance.init(app); Appearance.chooseAccent(AccentChoice.parse(value as String)) }
            "map.style" -> { Appearance.init(app); Appearance.chooseMapStyle(MapTiles.parse(value as String)) }
            "app.language" -> AppLocale.setFromBackground(app, value as String)
            "updates.notify" -> app.getSharedPreferences("updates", Context.MODE_PRIVATE).edit().putBoolean("notify", value as Boolean).apply()
            "health.write_workouts" -> WorkoutWriter.setEnabled(app, value as Boolean)
            "ring.allow_others" -> app.getSharedPreferences("ring", Context.MODE_PRIVATE).edit().putBoolean("ring.allow_others", value as Boolean).apply()
        }
    }
}

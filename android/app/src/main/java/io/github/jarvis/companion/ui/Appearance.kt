package io.github.jarvis.companion.ui

import android.content.Context
import android.content.res.Configuration
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/** Settings → Appearance: accent choice and theme mode (app prefs), plus the instance colour from /status. */
object Appearance {
    private var prefs: android.content.SharedPreferences? = null
    var choice by mutableStateOf(AccentChoice.INSTANCE); private set
    var mode by mutableStateOf(ThemeMode.DARK); private set
    var instanceColor by mutableStateOf(""); private set
    var mapStyle by mutableStateOf(MapStyle.AUTO); private set
    var systemDark by mutableStateOf(true)

    /** The kiosk's calmer night values are on ([LookSetting.calm]). */
    var calm by mutableStateOf(false); private set

    /** Called after the accent or the light/dark choice changed (home-screen widgets redraw). */
    var onChange: () -> Unit = {}

    val accent: Accent by derivedStateOf { AccentChoice.resolve(choice, instanceColor) }
    val dark: Boolean by derivedStateOf { mode.isDark(systemDark) }
    val palette: Palette by derivedStateOf { Palettes.resolve(accent, dark, calm) }

    @Synchronized
    fun init(context: Context) {
        systemDark = (context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
        if (prefs != null) return
        val p = context.applicationContext.getSharedPreferences("appearance", Context.MODE_PRIVATE)
        prefs = p
        choice = AccentChoice.parse(p.getString("accent", null))
        mode = LookSetting.resolve(p.getString(LookSetting.KEY, null), p.getString(LookSetting.OLD_KEY, null))
        instanceColor = p.getString("instance_color", "") ?: ""
        mapStyle = MapTiles.parse(p.getString("map_style", null))
    }

    /** Day or night values; called whenever a screen comes to the front. */
    fun tick(hour: Int = java.time.LocalTime.now().hour) {
        calm = LookSetting.calm(hour)
    }

    fun chooseAccent(v: String) {
        choice = AccentChoice.parse(v)
        prefs?.edit()?.putString("accent", choice)?.apply()
        onChange()
    }

    fun chooseMode(m: ThemeMode) {
        mode = m
        prefs?.edit()?.putString(LookSetting.KEY, m.id)?.apply()
        onChange()
    }

    fun chooseMapStyle(m: MapStyle) {
        mapStyle = m
        prefs?.edit()?.putString("map_style", m.id)?.apply()
    }

    /** Called with every /status answer; remembered so the next start already has the right accent. */
    fun updateInstanceColor(c: String) {
        if (c == instanceColor) return
        instanceColor = c
        prefs?.edit()?.putString("instance_color", c)?.apply()
        onChange()
    }
}

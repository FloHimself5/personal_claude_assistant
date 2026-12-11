package io.github.jarvis.companion.ui

import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager

/**
 * Launcher icons: the classic cyan and rose, plus one orb icon per [Accent]. One `<activity-alias>` each in the
 * manifest; exactly one is enabled. The launcher may take a few seconds to refresh after a switch (some launchers
 * briefly drop and re-add the home-screen icon), so switching happens when the app goes to the background.
 */
enum class LauncherVariant(val alias: String, val id: String) {
    CYAN("LauncherCyan", "cyan"),
    ROSE("LauncherRose", "rose"),
    ORB_BLUE("LauncherOrbBlue", "orb_blue"),
    ORB_PINK("LauncherOrbPink", "orb_pink"),
    ORB_GREEN("LauncherOrbGreen", "orb_green"),
    ORB_PURPLE("LauncherOrbPurple", "orb_purple"),
    ORB_ORANGE("LauncherOrbOrange", "orb_orange"),
    ORB_TEAL("LauncherOrbTeal", "orb_teal"),
}

object LauncherIcon {
    private const val PREFS = "launcher_icon"

    /** The orb icon that matches [accent]. */
    fun orbFor(accent: Accent): LauncherVariant = when (accent) {
        Accent.BLUE -> LauncherVariant.ORB_BLUE
        Accent.PINK -> LauncherVariant.ORB_PINK
        Accent.GREEN -> LauncherVariant.ORB_GREEN
        Accent.PURPLE -> LauncherVariant.ORB_PURPLE
        Accent.ORANGE -> LauncherVariant.ORB_ORANGE
        Accent.TEAL -> LauncherVariant.ORB_TEAL
    }

    fun parse(id: String?): LauncherVariant? = LauncherVariant.entries.firstOrNull { it.id == id }

    /** Rose for a pinkish accent (hue 290..350, clearly saturated); cyan for everything else. */
    fun variantFor(color: String): LauncherVariant {
        val c = color.trim()
        if (!Regex("#[0-9a-fA-F]{6}").matches(c)) return LauncherVariant.CYAN
        val r = c.substring(1, 3).toInt(16)
        val g = c.substring(3, 5).toInt(16)
        val b = c.substring(5, 7).toInt(16)
        val max = maxOf(r, g, b)
        val min = minOf(r, g, b)
        if (max == 0 || (max - min).toFloat() / max < 0.25f) return LauncherVariant.CYAN
        val d = (max - min).toFloat()
        var hue = when (max) {
            r -> ((g - b) / d) % 6f
            g -> (b - r) / d + 2f
            else -> (r - g) / d + 4f
        } * 60f
        if (hue < 0f) hue += 360f
        return if (hue in 290f..350f) LauncherVariant.ROSE else LauncherVariant.CYAN
    }

    /**
     * Which icon should be on the home screen: with "matches accent" the orb of [accent]; otherwise the manual
     * pick, or (nothing picked) the classic cyan/rose by instance colour.
     */
    fun choose(followAccent: Boolean, manual: LauncherVariant?, accent: Accent, instanceColor: String): LauncherVariant = when {
        followAccent -> orbFor(accent)
        manual != null -> manual
        else -> variantFor(instanceColor)
    }

    private fun prefs(context: Context) = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** "App icon matches accent": default off, so existing installs keep their icon. */
    fun followAccent(context: Context): Boolean = prefs(context).getBoolean("follow_accent", false)
    fun setFollowAccent(context: Context, on: Boolean) = prefs(context).edit().putBoolean("follow_accent", on).apply()
    fun manual(context: Context): LauncherVariant? = parse(prefs(context).getString("manual", null))
    fun setManual(context: Context, v: LauncherVariant?) = prefs(context).edit().putString("manual", v?.id).apply()

    /** Applies the current settings; call when the app goes to the background, not mid-use. */
    fun applyCurrent(context: Context) {
        Appearance.init(context)
        apply(context, choose(followAccent(context), manual(context), Appearance.accent, Appearance.instanceColor))
    }

    /** Enables [want]'s alias and disables the others, only when something changes. */
    fun apply(context: Context, want: LauncherVariant) {
        val pm = context.packageManager
        for (v in LauncherVariant.entries) {
            val cn = ComponentName(context.packageName, "io.github.jarvis.companion.${v.alias}")
            val state = if (v == want) PackageManager.COMPONENT_ENABLED_STATE_ENABLED else PackageManager.COMPONENT_ENABLED_STATE_DISABLED
            val isEnabled = when (pm.getComponentEnabledSetting(cn)) {
                PackageManager.COMPONENT_ENABLED_STATE_ENABLED -> true
                PackageManager.COMPONENT_ENABLED_STATE_DISABLED -> false
                else -> v == LauncherVariant.CYAN // DEFAULT = manifest value: only the cyan alias is enabled there
            }
            if (isEnabled != (v == want)) pm.setComponentEnabledSetting(cn, state, PackageManager.DONT_KILL_APP)
        }
    }
}

package io.github.jarvis.companion.ui

import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager

/**
 * Launcher icons: the glass orb in every [Accent]. One `<activity-alias>` each in the manifest; exactly one is enabled.
 * [CYAN] and [ROSE] are the oldest entries and look like [ORB_BLUE] and [ORB_PINK]; a phone keeps its enabled entry
 * across updates, so no name may go away. The launcher may take a few seconds to refresh after a switch (some launchers
 * briefly drop and re-add the home-screen icon), so switching happens when the app goes to the background.
 */
enum class LauncherVariant(val alias: String, val id: String, val look: Accent) {
    CYAN("LauncherCyan", "cyan", Accent.BLUE),
    ROSE("LauncherRose", "rose", Accent.PINK),
    ORB_BLUE("LauncherOrbBlue", "orb_blue", Accent.BLUE),
    ORB_PINK("LauncherOrbPink", "orb_pink", Accent.PINK),
    ORB_GREEN("LauncherOrbGreen", "orb_green", Accent.GREEN),
    ORB_PURPLE("LauncherOrbPurple", "orb_purple", Accent.PURPLE),
    ORB_ORANGE("LauncherOrbOrange", "orb_orange", Accent.ORANGE),
    ORB_TEAL("LauncherOrbTeal", "orb_teal", Accent.TEAL),
}

object LauncherIcon {
    private const val PREFS = "launcher_icon"

    /** One entry per look, for the picker in Settings. */
    val choices: List<LauncherVariant> = LauncherVariant.entries.distinctBy { it.look }

    /** The icon that matches [accent]. */
    fun orbFor(accent: Accent): LauncherVariant = when (accent) {
        Accent.BLUE -> LauncherVariant.ORB_BLUE
        Accent.PINK -> LauncherVariant.ORB_PINK
        Accent.GREEN -> LauncherVariant.ORB_GREEN
        Accent.PURPLE -> LauncherVariant.ORB_PURPLE
        Accent.ORANGE -> LauncherVariant.ORB_ORANGE
        Accent.TEAL -> LauncherVariant.ORB_TEAL
    }

    fun parse(id: String?): LauncherVariant? = LauncherVariant.entries.firstOrNull { it.id == id }

    /** The icon for an instance colour (`#rrggbb`): the nearest accent, blue when it is missing or grey. */
    fun variantFor(color: String): LauncherVariant = when (val accent = AccentChoice.fromColor(color)) {
        Accent.BLUE -> LauncherVariant.CYAN
        Accent.PINK -> LauncherVariant.ROSE
        else -> orbFor(accent)
    }

    /**
     * Which icon should be on the home screen: with "matches accent" the orb of [accent]; otherwise the manual
     * pick, or (nothing picked) the one for the instance colour.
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

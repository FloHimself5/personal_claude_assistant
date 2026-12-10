package io.github.jarvis.companion.ui

import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager

/**
 * Launcher icon per instance colour: cyan (default) or rose. Two `<activity-alias>` entries in the
 * manifest; exactly one is enabled. The launcher may take a few seconds to refresh after a switch.
 */
enum class LauncherVariant(val alias: String) {
    CYAN("LauncherCyan"),
    ROSE("LauncherRose"),
}

object LauncherIcon {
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

    /** Enables the alias for [color]'s variant and disables the other, only when something changes. */
    fun apply(context: Context, color: String) {
        val pm = context.packageManager
        val want = variantFor(color)
        for (v in LauncherVariant.entries) {
            val cn = ComponentName(context.packageName, "io.github.jarvis.companion.${v.alias}")
            val state = if (v == want) PackageManager.COMPONENT_ENABLED_STATE_ENABLED else PackageManager.COMPONENT_ENABLED_STATE_DISABLED
            val current = pm.getComponentEnabledSetting(cn)
            val isEnabled = when (current) {
                PackageManager.COMPONENT_ENABLED_STATE_ENABLED -> true
                PackageManager.COMPONENT_ENABLED_STATE_DISABLED -> false
                else -> v == LauncherVariant.CYAN // DEFAULT = manifest value: only the cyan alias is enabled there
            }
            if (isEnabled != (v == want)) pm.setComponentEnabledSetting(cn, state, PackageManager.DONT_KILL_APP)
        }
    }
}

package io.github.jarvis.companion.ui

import kotlin.math.abs
import kotlin.math.pow

/** The accent choices (hue in degrees). Pure Kotlin, so palette rules are JVM-testable. */
enum class Accent(val id: String, val hue: Float) {
    BLUE("blue", 197f),
    PINK("pink", 330f),
    GREEN("green", 145f),
    PURPLE("purple", 270f),
    ORANGE("orange", 28f),
    TEAL("teal", 172f),
}

enum class ThemeMode(val id: String) { SYSTEM("system"), LIGHT("light"), DARK("dark") }

/** What the user picked: "instance" (follow /status `instance.color`) or a fixed [Accent]. */
object AccentChoice {
    const val INSTANCE = "instance"

    fun parse(stored: String?): String = stored?.takeIf { it == INSTANCE || Accent.entries.any { a -> a.id == it } } ?: INSTANCE

    /** The accent for a stored choice; [instanceColor] is `#rrggbb` from /status (blank/unknown = Blue). */
    fun resolve(choice: String, instanceColor: String): Accent =
        Accent.entries.firstOrNull { it.id == choice } ?: fromColor(instanceColor)

    /** Nearest accent by hue; grey or invalid colours give Blue. */
    fun fromColor(color: String): Accent {
        val c = color.trim()
        if (!Regex("#[0-9a-fA-F]{6}").matches(c)) return Accent.BLUE
        val r = c.substring(1, 3).toInt(16) / 255f
        val g = c.substring(3, 5).toInt(16) / 255f
        val b = c.substring(5, 7).toInt(16) / 255f
        val max = maxOf(r, g, b)
        val min = minOf(r, g, b)
        val d = max - min
        if (max == 0f || d / max < 0.2f) return Accent.BLUE
        var hue = when (max) {
            r -> ((g - b) / d) % 6f
            g -> (b - r) / d + 2f
            else -> (r - g) / d + 4f
        } * 60f
        if (hue < 0f) hue += 360f
        return Accent.entries.minBy { val x = abs(it.hue - hue); minOf(x, 360f - x) }
    }
}

fun ThemeMode.isDark(systemDark: Boolean): Boolean = when (this) {
    ThemeMode.SYSTEM -> systemDark
    ThemeMode.LIGHT -> false
    ThemeMode.DARK -> true
}

/** All colours as ARGB longs; Theme.kt turns them into Compose colours and a Material 3 scheme. */
data class Palette(
    val dark: Boolean,
    val bgTop: Long, val bgBottom: Long, val panel: Long,
    val text: Long, val textMuted: Long,
    val accent: Long, val onAccent: Long,
    val primaryContainer: Long, val onPrimaryContainer: Long,
    val secondaryContainer: Long, val onSecondaryContainer: Long,
    val surfaceVariant: Long, val surfaceLowest: Long, val surfaceLow: Long, val surfaceHigh: Long, val surfaceHighest: Long,
    val glow: Long, val surface: Long, val surfaceStrong: Long, val border: Long, val borderSoft: Long,
    val warn: Long, val ok: Long, val error: Long, val onError: Long, val errorContainer: Long, val onErrorContainer: Long,
)

object Palettes {
    const val AA = 4.5

    fun resolve(accent: Accent, dark: Boolean): Palette = if (dark) dark(accent.hue) else light(accent.hue)

    private fun dark(h: Float): Palette {
        val bgTop = hsl(h, .55f, .18f)
        val bgBottom = 0xFF07090DL
        val panel = hsl(h, .45f, .10f)
        val text = hsl(h, 1f, .92f)
        val bgs = listOf(bgTop, bgBottom, panel)
        val accent = ensure(h, .85f, .62f, bgs, lighter = true)
        val containerS = hsl(h, .5f, .22f)
        val ctrl = hsl(h, .45f, .16f)
        return Palette(
            dark = true, bgTop = bgTop, bgBottom = bgBottom, panel = panel, text = text,
            textMuted = ensure(h, .35f, .62f, bgs, lighter = true),
            accent = accent, onAccent = onColor(accent),
            primaryContainer = bgTop, onPrimaryContainer = text,
            secondaryContainer = containerS, onSecondaryContainer = text,
            surfaceVariant = hsl(h, .42f, .13f), surfaceLowest = 0xFF080D12L, surfaceLow = hsl(h, .45f, .08f),
            surfaceHigh = ctrl, surfaceHighest = hsl(h, .45f, .19f),
            glow = withAlpha(accent, 0x59), surface = withAlpha(accent, 0x12), surfaceStrong = withAlpha(accent, 0x21),
            border = withAlpha(hsl(h, 1f, .78f), 0x59), borderSoft = withAlpha(hsl(h, 1f, .78f), 0x2E),
            warn = 0xFFFFC857L, ok = 0xFF5BE3A1L, error = 0xFFFF9AAAL,
            onError = 0xFF1A0006L, errorContainer = 0xFF4A1420L, onErrorContainer = 0xFFFFD9DEL,
        )
    }

    private fun light(h: Float): Palette {
        val bgTop = hsl(h, .6f, .93f)
        val bgBottom = hsl(h, .3f, .98f)
        val panel = hsl(h, .4f, .995f)
        val text = hsl(h, .4f, .10f)
        val bgs = listOf(bgTop, bgBottom, panel)
        val accent = ensure(h, .75f, .36f, bgs, lighter = false)
        val pc = hsl(h, .7f, .90f)
        val sc = hsl(h, .45f, .88f)
        return Palette(
            dark = false, bgTop = bgTop, bgBottom = bgBottom, panel = panel, text = text,
            textMuted = ensure(h, .15f, .38f, bgs, lighter = false),
            accent = accent, onAccent = onColor(accent),
            primaryContainer = pc, onPrimaryContainer = hsl(h, .6f, .12f),
            secondaryContainer = sc, onSecondaryContainer = hsl(h, .6f, .12f),
            surfaceVariant = hsl(h, .3f, .92f), surfaceLowest = 0xFFFFFFFFL, surfaceLow = hsl(h, .4f, .96f),
            surfaceHigh = hsl(h, .3f, .93f), surfaceHighest = hsl(h, .3f, .90f),
            glow = withAlpha(accent, 0x40), surface = withAlpha(accent, 0x14), surfaceStrong = withAlpha(accent, 0x26),
            border = withAlpha(accent, 0x66), borderSoft = withAlpha(accent, 0x33),
            warn = 0xFF7A4F00L, ok = 0xFF0B6E40L, error = 0xFFB3261EL,
            onError = 0xFFFFFFFFL, errorContainer = 0xFFF9DEDCL, onErrorContainer = 0xFF410E0BL,
        )
    }

    /** Black or white text, whichever reads better on [bg]. */
    fun onColor(bg: Long): Long = if (contrast(0xFF000000L, bg) >= contrast(0xFFFFFFFFL, bg)) 0xFF04080CL else 0xFFFFFFFFL

    /** Steps lightness from [l] (towards lighter or darker) until the colour reads AA on every background. */
    private fun ensure(h: Float, s: Float, l: Float, bgs: List<Long>, lighter: Boolean): Long {
        var x = l
        var c = hsl(h, s, x)
        while (bgs.any { contrast(c, it) < AA + 0.1 } && x in 0.02f..0.98f) {
            x += if (lighter) 0.01f else -0.01f
            c = hsl(h, s, x)
        }
        return c
    }

    fun withAlpha(rgb: Long, alpha: Int): Long = (alpha.toLong() shl 24) or (rgb and 0xFFFFFFL)

    fun hsl(h: Float, s: Float, l: Float): Long {
        val c = (1f - abs(2f * l - 1f)) * s
        val x = c * (1f - abs((h / 60f) % 2f - 1f))
        val m = l - c / 2f
        val (r, g, b) = when {
            h < 60f -> Triple(c, x, 0f)
            h < 120f -> Triple(x, c, 0f)
            h < 180f -> Triple(0f, c, x)
            h < 240f -> Triple(0f, x, c)
            h < 300f -> Triple(x, 0f, c)
            else -> Triple(c, 0f, x)
        }
        fun ch(v: Float) = ((v + m) * 255f + 0.5f).toInt().coerceIn(0, 255).toLong()
        return 0xFF000000L or (ch(r) shl 16) or (ch(g) shl 8) or ch(b)
    }

    /** WCAG contrast ratio of two opaque colours (alpha ignored). */
    fun contrast(a: Long, b: Long): Double {
        val la = luminance(a)
        val lb = luminance(b)
        return (maxOf(la, lb) + 0.05) / (minOf(la, lb) + 0.05)
    }

    private fun luminance(c: Long): Double {
        fun lin(v: Long): Double {
            val s = v / 255.0
            return if (s <= 0.03928) s / 12.92 else ((s + 0.055) / 1.055).pow(2.4)
        }
        return 0.2126 * lin((c shr 16) and 0xFF) + 0.7152 * lin((c shr 8) and 0xFF) + 0.0722 * lin(c and 0xFF)
    }
}

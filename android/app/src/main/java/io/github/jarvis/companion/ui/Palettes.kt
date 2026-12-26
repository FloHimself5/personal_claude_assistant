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

/** Settings > Look: [DARK] = "Always dark" (the default), [SYSTEM] = "Follow the phone"; [LIGHT] only from an earlier choice or by chat. */
enum class ThemeMode(val id: String) { SYSTEM("system"), LIGHT("light"), DARK("dark") }

/** The stored look (pure, so the migration is unit-tested). */
object LookSetting {
    /** New key since "always dark" is the default; under the older one "system" was only what nobody had changed. */
    const val KEY = "look"
    const val OLD_KEY = "mode"

    /**
     * The mode to start with: what was chosen since ([look]), else what an [old] install had. There "system" becomes
     * "always dark"; light was a choice of its own and stays.
     */
    fun resolve(look: String?, old: String?): ThemeMode =
        parse(look) ?: parse(old)?.takeIf { it != ThemeMode.SYSTEM } ?: ThemeMode.DARK

    private fun parse(v: String?) = ThemeMode.entries.firstOrNull { it.id == v }

    /** The kiosk's calmer night values: late in the evening and at night (the light colours have none). */
    fun calm(hour: Int): Boolean = hour >= 22 || hour < 6
}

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
    /** "On": switches, lit rooms (amber), and the text on it. */
    val on: Long, val onOn: Long,
    /** Quiet fills for something that needs you, and for news from Jarvis. */
    val warnContainer: Long, val infoContainer: Long,
)

object Palettes {
    const val AA = 4.5

    /** [calm]: the kiosk's night values (dark only). */
    fun resolve(accent: Accent, dark: Boolean, calm: Boolean = false): Palette = if (dark) dark(accent, calm) else light(accent.hue)

    /** The kiosk's neutral steps and signal colours (docs/design-system/tokens.json; a test keeps them equal). */
    private class Tokens(
        val bg0: Long, val bg1: Long, val bg2: Long, val bg3: Long, val text: Long, val muted: Long,
        val accent: Long, val accentDim: Long, val onAccent: Long, val on: Long, val onOn: Long,
        val ok: Long, val warn: Long, val bad: Long, val bannerBad: Long, val bannerWarn: Long, val bannerInfo: Long,
    )

    private val DAY = Tokens(
        bg0 = 0xFF0C1115L, bg1 = 0xFF161E25L, bg2 = 0xFF202B34L, bg3 = 0xFF30404CL, text = 0xFFEDF2F5L, muted = 0xFF9FAFBAL,
        accent = 0xFF4BB9EAL, accentDim = 0xFF124A61L, onAccent = 0xFF06202CL, on = 0xFFF3BE5CL, onOn = 0xFF2A1C04L,
        ok = 0xFF5BE3A1L, warn = 0xFFF3BE5CL, bad = 0xFFFF8F8FL, bannerBad = 0xFF3A1F1AL, bannerWarn = 0xFF3B2F12L, bannerInfo = 0xFF153545L,
    )
    private val NIGHT = Tokens(
        bg0 = 0xFF080B0EL, bg1 = 0xFF10161BL, bg2 = 0xFF182127L, bg3 = 0xFF25323BL, text = 0xFFD2DADEL, muted = 0xFF8D9CA6L,
        accent = 0xFF3A98C2L, accentDim = 0xFF0E3C4FL, onAccent = 0xFF04161FL, on = 0xFFCF9F4CL, onOn = 0xFF241803L,
        ok = 0xFF4CC08AL, warn = 0xFFCF9F4CL, bad = 0xFFD97A7AL, bannerBad = 0xFF2F1915L, bannerWarn = 0xFF30260EL, bannerInfo = 0xFF102A37L,
    )

    /** The surfaces are the same for every accent; Blue is the kiosk's own, the other hues get the same weight. */
    private fun dark(a: Accent, calm: Boolean): Palette {
        val t = if (calm) NIGHT else DAY
        val blue = a == Accent.BLUE
        val h = a.hue
        val accent = if (blue) t.accent else ensure(h, if (calm) .55f else .78f, if (calm) .5f else .62f, listOf(t.bg0, t.bg1, t.bg2), lighter = true)
        val dim = if (blue) t.accentDim else hsl(h, .55f, if (calm) .17f else .22f)
        return Palette(
            dark = true, bgTop = t.bg0, bgBottom = t.bg0, panel = t.bg1, text = t.text, textMuted = t.muted,
            accent = accent, onAccent = if (blue) t.onAccent else onColor(accent),
            primaryContainer = dim, onPrimaryContainer = t.text,
            secondaryContainer = t.bg3, onSecondaryContainer = t.text,
            surfaceVariant = t.bg2, surfaceLowest = t.bg0, surfaceLow = t.bg1, surfaceHigh = t.bg2, surfaceHighest = t.bg3,
            glow = withAlpha(accent, 0x59), surface = t.bg2, surfaceStrong = t.bg3, border = t.bg3, borderSoft = t.bg3,
            warn = t.warn, ok = t.ok, error = t.bad, onError = 0xFF2A0007L, errorContainer = t.bannerBad, onErrorContainer = t.text,
            on = t.on, onOn = t.onOn, warnContainer = t.bannerWarn, infoContainer = if (blue) t.bannerInfo else hsl(h, .45f, if (calm) .13f else .17f),
        )
    }

    private fun light(h: Float): Palette {
        val bgBottom = hsl(h, .3f, .955f)
        val bgTop = bgBottom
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
            surfaceHigh = hsl(h, .3f, .93f), surfaceHighest = hsl(h, .3f, .88f),
            // cards have no outline any more: white cards on a slightly darker page keep them apart
            glow = withAlpha(accent, 0x40), surface = hsl(h, .35f, .925f), surfaceStrong = hsl(h, .35f, .86f),
            border = hsl(h, .3f, .80f), borderSoft = hsl(h, .3f, .86f),
            warn = 0xFF7A4F00L, ok = 0xFF0B6E40L, error = 0xFFB3261EL,
            onError = 0xFFFFFFFFL, errorContainer = 0xFFF9DEDCL, onErrorContainer = 0xFF410E0BL,
            on = 0xFFE0A030L, onOn = 0xFF2A1C04L, warnContainer = 0xFFFCEFCDL, infoContainer = hsl(h, .6f, .91f),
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

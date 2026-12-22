package io.github.jarvis.companion.ui.front

import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.Appearance
import io.github.jarvis.companion.ui.Palette
import io.github.jarvis.companion.ui.Palettes

/**
 * The kiosk's surfaces in the app's accent (ARGB longs). Dark: the kiosk's own steps ("Fjord", hue 197 gives its exact
 * look). Light: the same roles built from the app's light palette. Accent, warning and error stay the app's tokens.
 */
data class FrontPalette(
    /** Page glow at the top, page, tile (bottom right), tile (top left), edges, raised bubble. */
    val glow: Long, val page: Long, val low: Long, val high: Long, val edge: Long, val bubble: Long,
    val text: Long, val muted: Long,
) {
    companion object {
        fun of(p: Palette, hue: Float): FrontPalette = if (p.dark) {
            // the kiosk's greys lean ten degrees further than its accent
            val h = (hue + 9f) % 360f
            FrontPalette(
                glow = Palettes.hsl(h - 5f, .48f, .12f), page = p.bgBottom, low = Palettes.hsl(h, .39f, .09f), high = Palettes.hsl(h, .36f, .135f),
                edge = Palettes.hsl(h, .37f, .21f), bubble = Palettes.hsl(h - 5f, .58f, .17f),
                text = Palettes.hsl(h, .31f, .93f), muted = Palettes.hsl(h, .20f, .70f),
            )
        } else FrontPalette(
            glow = p.bgTop, page = Palettes.hsl(hue, .32f, .955f), low = Palettes.hsl(hue, .45f, .975f), high = Palettes.hsl(hue, .4f, .998f),
            edge = Palettes.hsl(hue, .28f, .82f), bubble = Palettes.hsl(hue, .6f, .92f),
            text = p.text, muted = p.textMuted,
        )
    }
}

/** [FrontPalette] as Compose colours; follows the accent and the light/dark choice. */
object Front {
    private val p get() = FrontPalette.of(Appearance.palette, Appearance.accent.hue)
    val Glow get() = Color(p.glow)
    val Page get() = Color(p.page)
    val Low get() = Color(p.low)
    val High get() = Color(p.high)
    val Edge get() = Color(p.edge)
    val Bubble get() = Color(p.bubble)
    val Text get() = Color(p.text)
    val Muted get() = Color(p.muted)
}

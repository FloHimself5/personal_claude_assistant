package io.github.jarvis.companion.ui.front

import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.Appearance
import io.github.jarvis.companion.ui.Palette

/** The front page's surfaces: the same steps as everywhere in the app ([Palette], the kiosk's tokens). */
data class FrontPalette(
    /** Page, tile and panel, control or lifted tile, raised bubble over a section. */
    val page: Long, val low: Long, val high: Long, val bubble: Long,
    val text: Long, val muted: Long,
) {
    companion object {
        fun of(p: Palette) = FrontPalette(page = p.bgBottom, low = p.panel, high = p.surface, bubble = p.infoContainer, text = p.text, muted = p.textMuted)
    }
}

/** [FrontPalette] as Compose colours; follows the accent and the look setting. */
object Front {
    private val p get() = FrontPalette.of(Appearance.palette)
    val Page get() = Color(p.page)
    val Low get() = Color(p.low)
    val High get() = Color(p.high)
    val Bubble get() = Color(p.bubble)
    val Text get() = Color(p.text)
    val Muted get() = Color(p.muted)
}

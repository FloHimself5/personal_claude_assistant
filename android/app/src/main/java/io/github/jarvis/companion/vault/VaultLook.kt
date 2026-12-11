package io.github.jarvis.companion.vault

import io.github.jarvis.companion.ui.Palette

/** Pure look rules of the vault screens (unit-tested): type glyphs, sizes, and the colour pairs they draw with. */
object VaultLook {
    fun glyph(mime: String): String = when {
        mime.startsWith("image/") -> "🖼"
        mime == "application/pdf" -> "📄"
        mime.startsWith("text/") || mime == "application/json" -> "📝"
        mime.startsWith("audio/") -> "🎵"
        mime.startsWith("video/") -> "🎬"
        else -> "📦"
    }

    fun size(n: Long): String = when {
        n < 1024 -> "$n B"
        n < 1 shl 20 -> "${n / 1024} KB"
        else -> "%.1f MB".format(java.util.Locale.ROOT, n / 1048576.0)
    }

    fun day(createdAt: String): String = createdAt.take(10)

    /**
     * Every (foreground, background) token pair the vault screens use: text and muted text on the gradient and on
     * panels (sheets, dialogs, cards), the accent for icons and the FAB label on the accent. Each must reach WCAG AA.
     */
    fun pairs(p: Palette): List<Triple<String, Long, Long>> = buildList {
        // cards, sheets, menus and dialogs are filled with the opaque panel (translucent glass over bgTop falls short)
        val bgs = listOf("bgTop" to p.bgTop, "bgBottom" to p.bgBottom, "panel" to p.panel)
        for ((bgName, bg) in bgs) {
            add(Triple("text/$bgName", p.text, bg))
            add(Triple("textMuted/$bgName", p.textMuted, bg))
            add(Triple("accent/$bgName", p.accent, bg))
            add(Triple("error/$bgName", p.error, bg))
        }
        add(Triple("onAccent/accent", p.onAccent, p.accent))
    }
}

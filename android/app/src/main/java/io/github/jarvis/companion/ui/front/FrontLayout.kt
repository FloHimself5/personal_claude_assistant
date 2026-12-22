package io.github.jarvis.companion.ui.front

/** TALL: the orb on top of his line. SHORT and TINY: the orb on the left with the line beside it (TINY: smaller text). */
enum class FrontStep { TALL, SHORT, TINY }

/**
 * How the front page fills one screen. [orb] is the orb's canvas in dp, [sayLines] how many lines his sentence may take,
 * [sub] whether tiles have room for their third line, [scroll] whether the page may scroll (large fonts, or a window
 * that is lower than any phone held upright), [rowDp] the height of a normal tile row.
 */
data class FrontPlan(val step: FrontStep, val orb: Int, val sayLines: Int, val sub: Boolean, val scroll: Boolean, val rowDp: Int)

/** One row of the tile grid: one wide tile or two narrow ones. */
data class FrontRow(val tiles: List<String>) {
    val wide get() = tiles.size == 1
}

/** Pure layout rules of the front page (unit tested). Sizes are dp, text heights grow with the font scale. */
object FrontLayout {
    const val MAX_TILES = 7
    const val GAP = 10
    const val HEADER = 48
    const val PAD_TOP = 8
    const val PAD_BOTTOM = 14
    /** Between the system bars: phones of about 820 dp and more get the tall step, below about 690 dp the small one. */
    const val SHORT_BELOW = 770
    const val TINY_BELOW = 640

    /** From this font size on the page may scroll and text wraps instead of being cut. */
    const val LARGE_FONT = 1.3f

    /** From this font size on two tiles side by side would cut words: one column. */
    const val ONE_COLUMN_FONT = 1.6f

    /** Lower than this (landscape, split screen) nothing fits on one screen. */
    const val MIN_HEIGHT = 480

    /** Row weights as drawn: the wide first row a little taller, the last row (conversation, more) lower. */
    const val W_FIRST = 1.08f
    const val W_ROW = 1f
    const val W_LAST = .72f

    /** The first tile is wide, the others pair up; a single one left over fills its row. Very large fonts: one column. */
    fun rows(tiles: List<String>, font: Float = 1f): List<FrontRow> =
        if (tiles.isEmpty()) emptyList()
        else if (font >= ONE_COLUMN_FONT) tiles.map { FrontRow(listOf(it)) }
        else listOf(FrontRow(tiles.take(1))) + tiles.drop(1).chunked(2).map(::FrontRow)

    /** Height of the block above the tiles: orb, state and his line. */
    fun stage(step: FrontStep, orb: Int, sayLines: Int, font: Float): Float = when (step) {
        FrontStep.TALL -> (orb - 34) + 31 * font + sayLines * SAY_TALL * font + 16
        else -> maxOf(orb - 24f, 24 * font + sayLines * SAY_SHORT * font) + 8
    }

    /** What a tile needs so that nothing in it is cut. */
    fun need(step: FrontStep, sub: Boolean, font: Float): Float =
        if (step == FrontStep.TINY) 10 + (15 + 26 + if (sub) 18 else 0) * font
        else 16 + (17 + 32 + if (sub) 20 else 0) * font

    /** What the last row needs (a label and one line). */
    fun needLast(step: FrontStep, font: Float): Float = maxOf(48f, if (step == FrontStep.TINY) 10 + 33 * font else 14 + 38 * font)

    /** [height]: dp between the system bars; [tileRows]: rows of tiles without the last one. */
    fun plan(height: Int, font: Float, tileRows: Int): FrontPlan {
        val orbTall = minOf(206, Math.round(height * .235f))
        val base = when {
            height < TINY_BELOW -> FrontStep.TINY
            height < SHORT_BELOW -> FrontStep.SHORT
            else -> FrontStep.TALL
        }
        val options = buildList {
            if (base == FrontStep.TALL) add(Triple(FrontStep.TALL, orbTall, true))
            if (base != FrontStep.TINY) (if (height < 720) listOf(136, 120) else listOf(168, 136, 120)).forEach { add(Triple(FrontStep.SHORT, it, true)) }
            listOf(104, 88).forEach { add(Triple(FrontStep.TINY, it, true)) }
            add(Triple(FrontStep.TINY, 88, false))
        }
        val large = font >= LARGE_FONT
        val pick = options.firstOrNull { (step, orb, sub) ->
            val unit = unit(height, step, orb, font, tileRows)
            unit * W_ROW >= need(step, sub, font) && unit * W_LAST >= needLast(step, font)
        }
        if (pick == null && (large || height < MIN_HEIGHT)) {
            val step = if (base == FrontStep.TALL) FrontStep.SHORT else base
            return FrontPlan(step, if (step == FrontStep.TINY) 104 else 120, 6, sub = true, scroll = true, rowDp = Math.round(need(step, true, font)))
        }
        val (step, orb, sub) = pick ?: options.last()
        val unit = unit(height, step, orb, font, tileRows)
        // a longer answer may use what the tiles do not need
        val spare = (unit - need(step, sub, font)).coerceAtLeast(0f) * weights(tileRows)
        val beside = if (step == FrontStep.TALL) 0f else ((orb - 24f) - 24 * font).coerceAtLeast(0f) - MIN_LINES_SHORT * SAY_SHORT * font
        val line = (if (step == FrontStep.TALL) SAY_TALL else SAY_SHORT) * font
        val lines = minLines(step) + ((spare + beside.coerceAtLeast(0f)) / line).toInt()
        return FrontPlan(step, orb, lines.coerceIn(minLines(step), 7), sub, scroll = large, rowDp = Math.round(unit))
    }

    /** Lines his sentence always has room for. */
    fun minLines(step: FrontStep) = if (step == FrontStep.TALL) 2 else MIN_LINES_SHORT

    private fun weights(tileRows: Int) = (if (tileRows > 0) W_FIRST + (tileRows - 1) * W_ROW else 0f) + W_LAST

    /** Height of a row of weight 1 when the rows share what the header and the stage leave. */
    private fun unit(height: Int, step: FrontStep, orb: Int, font: Float, tileRows: Int): Float =
        (height - PAD_TOP - PAD_BOTTOM - maxOf(HEADER.toFloat(), 34 * font) - stage(step, orb, minLines(step), font) - GAP * tileRows) / weights(tileRows)

    private const val SAY_TALL = 25f
    private const val SAY_SHORT = 22.5f
    private const val MIN_LINES_SHORT = 3
}

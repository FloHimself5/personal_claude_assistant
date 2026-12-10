package io.github.jarvis.companion.health

import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

/** A sleep stage, epoch seconds; [type] is awake|light|deep|rem|sleeping|out_of_bed|awake_in_bed|unknown. */
data class StageSpan(val start: Long, val end: Long, val type: String)

data class SleepSpan(val start: Long, val end: Long, val stages: List<StageSpan>)

data class SleepTotals(
    val totalMin: Int,
    val deepMin: Int,
    val remMin: Int,
    val lightMin: Int,
    val awakeMin: Int,
    val start: Long,
    val end: Long,
)

/** Pure helpers for turning Health Connect records into the server's per-day summaries. */
object HealthMath {
    private val ASLEEP = setOf("light", "deep", "rem", "sleeping")
    private val AWAKE = setOf("awake", "awake_in_bed", "out_of_bed")

    /** Health Connect `SleepSessionRecord.STAGE_TYPE_*` → name. */
    fun stageName(type: Int): String = when (type) {
        1 -> "awake"
        2 -> "sleeping"
        3 -> "out_of_bed"
        4 -> "light"
        5 -> "deep"
        6 -> "rem"
        7 -> "awake_in_bed"
        else -> "unknown"
    }

    /** The day a night belongs to: the local date it ended (same rule as the Zepp provider). */
    fun dayOf(epochS: Long, zone: ZoneId): LocalDate = Instant.ofEpochSecond(epochS).atZone(zone).toLocalDate()

    /**
     * Totals over all sleep sessions of one day (night + naps). Without stages the whole session counts
     * as sleep; with stages, unknown/"sleeping" stages count as light only for the total.
     */
    fun sleepTotals(sessions: List<SleepSpan>): SleepTotals? {
        if (sessions.isEmpty()) return null
        var total = 0L
        var deep = 0L
        var rem = 0L
        var light = 0L
        var awake = 0L
        for (s in sessions) {
            if (s.stages.isEmpty()) {
                total += (s.end - s.start).coerceAtLeast(0)
                continue
            }
            for (st in s.stages) {
                val d = (st.end - st.start).coerceAtLeast(0)
                when (st.type) {
                    "deep" -> deep += d
                    "rem" -> rem += d
                    "light" -> light += d
                }
                if (st.type in ASLEEP) total += d
                if (st.type in AWAKE) awake += d
            }
        }
        // the main sleep = the longest session; its start/end are bed and wake times
        val main = sessions.maxBy { it.end - it.start }
        return SleepTotals(
            (total / 60).toInt(), (deep / 60).toInt(), (rem / 60).toInt(), (light / 60).toInt(), (awake / 60).toInt(),
            main.start, main.end,
        )
    }

    /**
     * Splits list sizes into upload batches so no batch exceeds the per-list caps (server limits are higher).
     * Returns, per batch, the index ranges for each list (same order as [sizes]).
     */
    fun batches(sizes: List<Int>, caps: List<Int>): List<List<IntRange>> {
        val n = sizes.indices.maxOfOrNull { i -> if (sizes[i] == 0) 0 else (sizes[i] + caps[i] - 1) / caps[i] } ?: 0
        return (0 until maxOf(n, 1)).map { b ->
            sizes.indices.map { i ->
                val from = (b * caps[i]).coerceAtMost(sizes[i])
                from until (from + caps[i]).coerceAtMost(sizes[i])
            }
        }
    }

    /** Short exercise type names for the common Health Connect types; others become "exercise_<n>". */
    fun exerciseName(type: Int, known: Map<Int, String>): String = known[type] ?: "exercise_$type"
}

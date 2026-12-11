package io.github.jarvis.companion.data

import java.util.Locale

/** A set read from a spoken phrase: [exerciseId] only when an exercise name was said. */
data class VoiceSet(val exerciseId: Int?, val weightKg: Double?, val reps: Int, val sets: Int = 1)

/**
 * Offline reading of what the on-device SpeechRecognizer heard, e.g. "Bankdrücken 80 Kilo 8 Wiederholungen" or
 * "bench press 80 kg 8 reps" ("3x8 mit 60", "3 Sätze à 8 mit 60 kg" work too). A small mirror of the server's
 * `workouts/parse.py`; the server stays the one that reads online phrases. Pure and unit-tested.
 */
object WorkoutVoice {
    private const val NUM = """(\d+(?:\.\d+)?)"""
    private val TIMES = Regex("""(\d+)\s*[x×]\s*(\d+)""")
    private val SETS = Regex("""(\d+)\s*(?:sätze|saetze|satz|sets?)\b(?:\s*(?:à|a|of|je|zu|mit je))?""")
    private val WEIGHT = Regex("""$NUM\s*(kg|kilogramm|kilo|lbs?|pounds?)""")
    private val REPS = Regex("""(\d+)\s*(?:wiederholungen|wiederholung|wdh|reps?|repetitions?|mal|times)""")
    private val BARE_WEIGHT = Regex("""(?<!\p{L})(?:mit|at|@|bei|with)\s*$NUM""")
    private val NUMBER = Regex(NUM)
    private val FILLER = Regex("""\b(und|and|then|dann|mit|with|at|bei|je|a|of|von|fur|for|an|the|der|die|das|ein|eine|satz|satze|sets?)\b""")

    private fun fold(s: String) = s.lowercase(Locale.ROOT).replace("ä", "a").replace("ö", "o").replace("ü", "u").replace("ß", "ss")
        .replace(Regex("""[^a-z0-9 ]"""), " ").replace(Regex("""\s+"""), " ").trim()

    /** The exercise whose name is in [text] (longest wins), or one that [text] names part of ("bench" for "Bench press"). */
    fun findExercise(text: String, exercises: List<WoExercise>): WoExercise? {
        val t = fold(text).replace(FILLER, " ").replace(Regex("""\s+"""), " ").trim()
        if (t.isEmpty()) return null
        val names = exercises.flatMap { e -> listOf(e.nameEn, e.nameDe).distinct().map { fold(it) to e } }.filter { it.first.isNotEmpty() }
        names.filter { (n, _) -> " $t ".contains(" $n ") }.maxByOrNull { it.first.length }?.let { return it.second }
        return if (t.length >= 3) names.filter { (n, _) -> " $n ".contains(" $t ") }.minByOrNull { it.first.length }?.second else null
    }

    /**
     * [unit] ("kg" or "lb") is what a bare weight ("mit 60") means. Null unless there are reps and either an
     * exercise name was said or [fallbackExercise] is given.
     */
    fun parse(phrase: String, exercises: List<WoExercise>, unit: String = "kg", fallbackExercise: Int? = null): VoiceSet? {
        var t = " " + phrase.lowercase(Locale.ROOT).replace(Regex("""(\d),(\d)"""), "$1.$2") + " "
        var sets = 1
        var reps: Int? = null
        var weight: Double? = null

        fun take(re: Regex, use: (MatchResult) -> Unit) {
            val m = re.find(t) ?: return
            use(m)
            t = t.removeRange(m.range)
        }
        take(TIMES) { sets = it.groupValues[1].toInt(); reps = it.groupValues[2].toInt() }
        take(SETS) { sets = it.groupValues[1].toInt() }
        take(WEIGHT) { m ->
            val v = m.groupValues[1].toDouble()
            weight = if (m.groupValues[2].startsWith("lb") || m.groupValues[2].startsWith("pound")) WorkoutLogic.toKg(v, "lb") else v
        }
        take(REPS) { reps = it.groupValues[1].toInt() }
        if (weight == null) take(BARE_WEIGHT) { weight = WorkoutLogic.toKg(it.groupValues[1].toDouble(), unit) }
        val nums = NUMBER.findAll(t).map { it.value.toDouble() }.toList()
        if (nums.isNotEmpty() && (reps == null || weight == null)) {
            when {
                reps == null && weight == null && nums.size >= 2 -> { weight = WorkoutLogic.toKg(nums[0], unit); reps = nums[1].toInt() }
                reps == null && nums.size == 1 -> reps = nums[0].toInt()
                weight == null && reps != null && nums.size == 1 -> weight = WorkoutLogic.toKg(nums[0], unit)
            }
            t = t.replace(NUMBER, " ")
        }
        val r = reps?.takeIf { it in 1..1000 } ?: return null
        val w = weight?.takeIf { it > 0 && it <= 1000 }
        val ex = findExercise(t, exercises)?.id
        if (ex == null && fallbackExercise == null) return null
        return VoiceSet(ex, w, r, sets.coerceIn(1, 20))
    }
}

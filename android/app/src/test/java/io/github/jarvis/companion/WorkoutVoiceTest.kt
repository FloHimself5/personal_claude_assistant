package io.github.jarvis.companion

import io.github.jarvis.companion.data.LocalSet
import io.github.jarvis.companion.data.LocalWorkout
import io.github.jarvis.companion.data.WoExercise
import io.github.jarvis.companion.data.WorkoutOffline
import io.github.jarvis.companion.data.WorkoutVoice
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class WorkoutVoiceTest {
    private val ex = listOf(
        WoExercise(1, "bench_press", "Bench press", "Bankdrücken", "weight", false),
        WoExercise(2, "squat", "Squat", "Kniebeuge", "weight", false),
        WoExercise(-3, "custom_local", "Cable fly", "Cable fly", "weight", true),
    )

    @Test
    fun germanPhraseWithNameWeightAndReps() {
        val v = WorkoutVoice.parse("Bankdrücken 80 Kilo 8 Wiederholungen", ex)!!
        assertEquals(1, v.exerciseId)
        assertEquals(80.0, v.weightKg!!, 0.0)
        assertEquals(8, v.reps)
        assertEquals(1, v.sets)
    }

    @Test
    fun englishPhrase() {
        val v = WorkoutVoice.parse("bench press 80 kg 8 reps", ex)!!
        assertEquals(1, v.exerciseId)
        assertEquals(80.0, v.weightKg!!, 0.0)
        assertEquals(8, v.reps)
    }

    @Test
    fun setsTimesRepsWithBareWeightUsesTheMicsExercise() {
        val v = WorkoutVoice.parse("3x8 mit 62,5", ex, fallbackExercise = 2)!!
        assertNull(v.exerciseId)
        assertEquals(3, v.sets)
        assertEquals(8, v.reps)
        assertEquals(62.5, v.weightKg!!, 0.0)
    }

    @Test
    fun poundsAreConvertedAndBareNumbersFollowThePreferredUnit() {
        assertEquals(45.359, WorkoutVoice.parse("squat 100 lbs 5 reps", ex)!!.weightKg!!, 0.01)
        assertEquals(45.359, WorkoutVoice.parse("squat 100 5 reps", ex, unit = "lb")!!.weightKg!!, 0.01)
    }

    @Test
    fun twoBareNumbersAreWeightThenReps() {
        val v = WorkoutVoice.parse("Kniebeuge 100 5", ex)!!
        assertEquals(2, v.exerciseId)
        assertEquals(100.0, v.weightKg!!, 0.0)
        assertEquals(5, v.reps)
    }

    @Test
    fun customExerciseByNameAndPartialName() {
        assertEquals(-3, WorkoutVoice.parse("cable fly 20 kg 12 reps", ex)!!.exerciseId)
        assertEquals(1, WorkoutVoice.findExercise("bench", ex)?.id)
    }

    @Test
    fun unreadablePhrasesGiveNull() {
        assertNull(WorkoutVoice.parse("irgendwas", ex, fallbackExercise = 1))
        assertNull(WorkoutVoice.parse("80 kg", ex, fallbackExercise = 1)) // no reps
        assertNull(WorkoutVoice.parse("80 kg 8 reps", ex)) // no exercise anywhere
    }

    @Test
    fun syncBodyNamesAnExerciseMadeOfflineAndRemapKeepsTheSets() {
        val s = LocalSet("s1", -9, -3, 20.0, 12, null, null, false, "2026-12-07T18:05:00")
        val w = LocalWorkout("w1", -1, "2026-12-07T18:00:00", sets = listOf(s), order = listOf(-3))
        val body = WorkoutOffline.syncBody(w) { id -> ex.firstOrNull { it.id == id } }
        val row = body.getJSONArray("sets").getJSONObject(0)
        assertEquals("Cable fly", row.getJSONObject("exercise").getString("name"))
        assertEquals("s1", row.getString("client_id"))
        val mapped = WorkoutOffline.remapExercise(w, -3, 77)
        assertEquals(77, mapped.sets[0].exerciseId)
        assertEquals(listOf(77), mapped.order)
        assertEquals(false, WorkoutOffline.syncBody(mapped).getJSONArray("sets").getJSONObject(0).has("exercise"))
    }
}

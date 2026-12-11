package io.github.jarvis.companion

import io.github.jarvis.companion.data.SuggestionInput
import io.github.jarvis.companion.data.Suggestions
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SuggestionsTest {
    private fun ids(i: SuggestionInput) = Suggestions.select(i).map { it.id }

    @Test fun nothingAtMidday() = assertTrue(ids(SuggestionInput(hour = 13)).isEmpty())

    @Test fun morningBriefingAndCommute() =
        assertEquals(listOf("briefing", "commute"), ids(SuggestionInput(hour = 7, features = mapOf("commute" to true))))

    @Test fun morningWithoutCommuteFeature() = assertEquals(listOf("briefing"), ids(SuggestionInput(hour = 7)))

    @Test fun briefingOffHidesBriefing() =
        assertTrue("briefing" !in ids(SuggestionInput(hour = 7, features = mapOf("briefing" to false))))

    @Test fun supermarketZoneSuggestsShopping() {
        val i = SuggestionInput(hour = 15, insideZones = setOf("Corner Supermarket"), features = mapOf("kitchen" to true))
        assertEquals(listOf("shopping"), ids(i))
        assertTrue(ids(i.copy(features = emptyMap())).isEmpty())
        assertTrue(ids(i.copy(insideZones = setOf("Home"))).isEmpty())
    }

    @Test fun eveningSuggestsTomorrow() = assertEquals(listOf("tomorrow"), ids(SuggestionInput(hour = 20)))

    @Test fun leaveByComesFirstAndReplacesCommute() {
        val i = SuggestionInput(hour = 8, leaveAt = 1L, features = mapOf("commute" to true))
        assertEquals(listOf("route", "briefing"), ids(i))
    }

    @Test fun cappedAtThree() {
        val i = SuggestionInput(hour = 8, leaveAt = 1L, insideZones = setOf("Store"), features = mapOf("kitchen" to true, "commute" to true))
        assertEquals(3, Suggestions.select(i).size)
    }
}

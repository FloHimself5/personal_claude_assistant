package io.github.jarvis.companion

import io.github.jarvis.companion.ui.OrbInput
import io.github.jarvis.companion.ui.OrbLogic
import io.github.jarvis.companion.ui.OrbState
import io.github.jarvis.companion.ui.OrbStyle
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OrbLogicTest {
    private fun r(i: OrbInput) = OrbLogic.resolve(i)

    @Test
    fun idleWhenNothingHappens() = assertEquals(OrbState.IDLE, r(OrbInput()))

    @Test
    fun voiceStatesWinOverEverything() {
        val busy = OrbInput(typing = true, needsYou = true, agents = 2, connected = false)
        assertEquals(OrbState.CANCEL, r(busy.copy(cancelArmed = true, recording = true)))
        assertEquals(OrbState.RECORDING, r(busy.copy(recording = true, listening = true)))
        assertEquals(OrbState.LISTENING, r(busy.copy(listening = true, speaking = true)))
        assertEquals(OrbState.SPEAKING, r(busy.copy(speaking = true)))
    }

    @Test
    fun offlineBeforeWork() {
        assertEquals(OrbState.OFFLINE, r(OrbInput(connected = false, typing = true, agents = 1)))
    }

    @Test
    fun thinkingThenNeedsYouThenTools() {
        assertEquals(OrbState.THINKING, r(OrbInput(sending = true, needsYou = true)))
        assertEquals(OrbState.THINKING, r(OrbInput(typing = true, agents = 3)))
        assertEquals(OrbState.NEEDS_YOU, r(OrbInput(needsYou = true, agents = 3)))
        assertEquals(OrbState.TOOLS, r(OrbInput(agents = 1)))
    }

    @Test
    fun needsYouFromWaitingJobsOrInboxAsks() {
        assertTrue(OrbLogic.needsYou(1, emptyList()))
        assertTrue(OrbLogic.needsYou(0, listOf("money", "approval")))
        assertTrue(OrbLogic.needsYou(0, listOf("question")))
        assertFalse(OrbLogic.needsYou(0, listOf("money", "digest", "mail")))
        assertFalse(OrbLogic.needsYou(0, emptyList()))
    }

    @Test
    fun stylesFollowThePicks() {
        assertEquals(OrbStyle.H, OrbLogic.style(OrbState.IDLE))
        assertEquals(OrbStyle.A, OrbLogic.style(OrbState.LISTENING))
        assertEquals(OrbStyle.A, OrbLogic.style(OrbState.RECORDING))
        assertEquals(OrbStyle.C, OrbLogic.style(OrbState.THINKING))
        assertEquals(OrbStyle.H, OrbLogic.style(OrbState.SPEAKING))
        assertEquals(OrbStyle.H, OrbLogic.style(OrbState.TOOLS))
        assertEquals(OrbStyle.H, OrbLogic.style(OrbState.NEEDS_YOU))
        assertEquals(OrbStyle.C, OrbLogic.style(OrbState.OFFLINE))
    }

    @Test
    fun hapticsOnTheThreeMoments() {
        assertFalse(OrbLogic.buzz(OrbState.IDLE, OrbState.RECORDING)) // press-down ticks instead
        assertFalse(OrbLogic.buzz(OrbState.CANCEL, OrbState.RECORDING))
        assertTrue(OrbLogic.buzz(OrbState.THINKING, OrbState.IDLE))
        assertTrue(OrbLogic.buzz(OrbState.THINKING, OrbState.SPEAKING))
        assertFalse(OrbLogic.buzz(OrbState.THINKING, OrbState.OFFLINE))
        assertTrue(OrbLogic.buzz(OrbState.TOOLS, OrbState.NEEDS_YOU))
        assertFalse(OrbLogic.buzz(OrbState.NEEDS_YOU, OrbState.NEEDS_YOU))
        assertFalse(OrbLogic.buzz(OrbState.IDLE, OrbState.TOOLS))
        assertFalse(OrbLogic.buzz(OrbState.IDLE, OrbState.OFFLINE))
    }

    @Test
    fun coloursFollowAccentExceptFixedStates() {
        assertEquals(197f, OrbLogic.hue(OrbState.IDLE, 197f).h, 0.01f)
        assertEquals(330f, OrbLogic.hue(OrbState.IDLE, 330f).h, 0.01f)
        assertEquals(35f, OrbLogic.hue(OrbState.THINKING, 330f).h2, 0.01f) // wraps past 360
        assertEquals(347f, OrbLogic.hue(OrbState.RECORDING, 145f).h, 0.01f)
        assertEquals(40f, OrbLogic.hue(OrbState.NEEDS_YOU, 145f).h, 0.01f)
        assertTrue(OrbLogic.hue(OrbState.OFFLINE, 197f).s < .2f)
    }

    @Test
    fun levelsAndDotsStayInRange() {
        for (i in 0..2000) {
            val v = OrbLogic.simulatedLevel(i * 0.013f)
            assertTrue(v in 0f..1f)
            val b = OrbLogic.beat(i * 0.013f, 1.8f)
            assertTrue(b in 0f..1f)
        }
        assertEquals(0, OrbLogic.orbitDots(0))
        assertEquals(3, OrbLogic.orbitDots(7))
        assertTrue(OrbLogic.voiced(OrbState.SPEAKING))
        assertFalse(OrbLogic.voiced(OrbState.THINKING))
    }
}

package io.github.jarvis.companion

import io.github.jarvis.companion.car.DriveAction
import io.github.jarvis.companion.car.DriveLogic
import io.github.jarvis.companion.voice.AutoPlay
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DriveTest {
    @Test fun carEventsMapToDriving() {
        assertEquals(true, DriveLogic.drivingFor("connected"))
        assertEquals(false, DriveLogic.drivingFor("disconnected"))
        assertNull(DriveLogic.drivingFor("other"))
        assertEquals("""{"on":true}""", DriveLogic.body(true))
    }

    @Test fun driveActionsHavePromptsExceptTalk() {
        assertNull(DriveAction.TALK.prompt)
        DriveAction.entries.filter { it != DriveAction.TALK }.forEach { assertNotNull(it.prompt) }
    }

    @Test fun repliesAreSpokenOnlyWhileDriving() {
        assertTrue(DriveLogic.speakReply(ttsOn = true, driving = true, screenOpen = true, alreadyPlayed = false))
        assertFalse(DriveLogic.speakReply(ttsOn = false, driving = true, screenOpen = true, alreadyPlayed = false))
        assertFalse(DriveLogic.speakReply(ttsOn = true, driving = false, screenOpen = true, alreadyPlayed = false))
        assertFalse(DriveLogic.speakReply(ttsOn = true, driving = true, screenOpen = true, alreadyPlayed = true))
    }

    @Test fun drivingAutoPlaysWithoutPushToTalk() {
        assertTrue(AutoPlay.shouldPlay(true, true, null, 0, false, driving = true))
        assertFalse(AutoPlay.shouldPlay(false, true, null, 0, false, driving = true))
        assertFalse(AutoPlay.shouldPlay(true, true, null, 0, false))
    }
}

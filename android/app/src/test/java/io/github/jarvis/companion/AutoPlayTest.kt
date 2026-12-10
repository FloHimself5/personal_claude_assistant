package io.github.jarvis.companion

import io.github.jarvis.companion.voice.AutoPlay
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AutoPlayTest {
    private fun decide(
        enabled: Boolean = true,
        visible: Boolean = true,
        sentAt: Long? = 1_000,
        now: Long = 20_000,
        played: Boolean = false,
    ) = AutoPlay.shouldPlay(enabled, visible, sentAt, now, played)

    @Test fun answersRecentPushToTalk() = assertTrue(decide())

    @Test fun withinTwoMinutesOnly() {
        assertTrue(decide(now = 1_000 + AutoPlay.WINDOW_MS))
        assertFalse(decide(now = 1_001 + AutoPlay.WINDOW_MS))
    }

    @Test fun noPendingPushToTalkMeansNoAutoPlay() = assertFalse(decide(sentAt = null))

    @Test fun respectsSettingAndForeground() {
        assertFalse(decide(enabled = false))
        assertFalse(decide(visible = false))
    }

    @Test fun playsOnlyOnce() = assertFalse(decide(played = true))

    @Test fun clockGoingBackwardsIsIgnored() = assertFalse(decide(sentAt = 50_000, now = 20_000))
}

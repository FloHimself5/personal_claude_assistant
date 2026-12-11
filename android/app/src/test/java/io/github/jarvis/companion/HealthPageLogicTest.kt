package io.github.jarvis.companion

import io.github.jarvis.companion.ui.HealthPageLogic
import io.github.jarvis.companion.ui.HealthPageLogic.Tab
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HealthPageLogicTest {
    @Test
    fun todayTrainingSyncWhenBothAreOn() {
        val tabs = HealthPageLogic.tabs(health = true, workouts = true)
        assertEquals(listOf(Tab.TODAY, Tab.TRAINING, Tab.SYNC), tabs)
        assertTrue(HealthPageLogic.showSwitch(tabs))
    }

    @Test
    fun workoutsOnlyHidesTodayAndSyncAndSwitch() {
        val tabs = HealthPageLogic.tabs(health = false, workouts = true)
        assertEquals(listOf(Tab.TRAINING), tabs)
        assertFalse(HealthPageLogic.showSwitch(tabs))
    }

    @Test
    fun healthOnlyShowsTodayAndSync() {
        val tabs = HealthPageLogic.tabs(health = true, workouts = false)
        assertEquals(listOf(Tab.TODAY, Tab.SYNC), tabs)
        assertTrue(HealthPageLogic.showSwitch(tabs))
    }

    @Test
    fun trendsNeedADashboardAndServerSync() {
        assertTrue(HealthPageLogic.showTrends(true, true))
        assertTrue(HealthPageLogic.showTrends(null, true))
        assertFalse(HealthPageLogic.showTrends(false, true))
        assertFalse(HealthPageLogic.showTrends(true, false))
    }

    @Test
    fun zeppTipOnlyWithoutDataAndUntilDismissed() {
        assertTrue(HealthPageLogic.showZeppTip(0, false))
        assertFalse(HealthPageLogic.showZeppTip(0, true))
        assertFalse(HealthPageLogic.showZeppTip(3, false))
    }
}

package io.github.jarvis.companion

import io.github.jarvis.companion.data.HomeGroup
import io.github.jarvis.companion.data.HomeLight
import io.github.jarvis.companion.data.HomeModel
import io.github.jarvis.companion.data.HomeState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HomeModelTest {
    private fun light(id: String, on: Boolean, color: Boolean = true, ct: Boolean = true) =
        HomeLight(id, "Lamp $id", on, if (on) 80 else 0, true, color, ct)

    private val state = HomeState(
        groups = listOf(
            HomeGroup("r1", "room", "Room A", "g1", true, 80, listOf(light("1", true), light("2", false)), emptyList()),
            HomeGroup("r2", "room", "Room B", "g2", false, null, listOf(light("3", false)), emptyList()),
        ),
        otherLights = listOf(light("4", false)),
        allGroupedLight = "g0",
        anyOn = true,
    )

    @Test
    fun setLightUpdatesLampAndRoom() {
        val off = HomeModel.setLight(state, "1", on = false)
        assertFalse(off.groups[0].lights[0].on)
        assertFalse(off.groups[0].on)
        assertFalse(off.anyOn)
        val dim = HomeModel.setLight(state, "3", brightness = 30)
        assertEquals(30, dim.groups[1].lights[0].brightness)
        assertTrue(dim.groups[1].on)
        assertTrue(HomeModel.setLight(state, "2", brightness = 0).groups[0].lights.none { it.id == "2" && it.on })
    }

    @Test
    fun setGroupAndAll() {
        val on = HomeModel.setGroup(state, "g2", on = true)
        assertTrue(on.groups[1].on && on.groups[1].lights.all { it.on })
        assertTrue(on.groups[0].lights[1].on.not()) // other room untouched
        val allOff = HomeModel.setGroup(state, "g0", on = false)
        assertFalse(allOff.anyOn)
        assertTrue(allOff.groups.all { g -> !g.on && g.lights.none { it.on } })
        val dim = HomeModel.setGroup(state, "g1", brightness = 0)
        assertFalse(dim.groups[0].on)
    }

    @Test
    fun presetsMatchCapabilities() {
        assertEquals(HomeModel.PRESETS.size, HomeModel.presetsFor(light("1", true)).size)
        assertEquals(listOf("warm", "neutral", "cold"), HomeModel.presetsFor(light("1", true, color = false)).map { it.value })
        assertTrue(HomeModel.presetsFor(light("1", true, color = false, ct = false)).isEmpty())
    }
}

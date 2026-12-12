package io.github.jarvis.companion

import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Plug
import io.github.jarvis.companion.data.PlugModel
import io.github.jarvis.companion.data.PlugsApi
import io.github.jarvis.companion.data.parsePlugs
import io.github.jarvis.companion.ui.PlugsController
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HomePlugsTest {
    private val heater = Plug("Heater", false, true, true, 120.4)
    private val nas = Plug("Server", true, true, true, 20.0)
    private val gone = Plug("Lamp", false, false, false, null, "timeout")

    private class Fake(var list: List<Plug>, var failWith: ApiException? = null) : PlugsApi {
        val calls = mutableListOf<Triple<String, Boolean, Boolean>>()
        override suspend fun plugs(): List<Plug> { failWith?.let { throw it }; return list }
        override suspend fun setPlug(name: String, on: Boolean, confirm: Boolean): Plug {
            calls += Triple(name, on, confirm)
            failWith?.let { throw it }
            return list.first { it.name == name }.copy(on = on)
        }
        override suspend fun plugsAllOff(): List<Plug> { failWith?.let { throw it }; return PlugModel.allOff(list) }
    }

    private fun ctl(f: Fake) = PlugsController(CoroutineScope(Dispatchers.Unconfined), { f })

    @Test
    fun parsesPlugsIncludingUnreachable() {
        val l = parsePlugs(JSONObject("""{"plugs":[{"name":"A","critical":true,"reachable":true,"on":true,"power_w":5.5},{"name":"B","reachable":false,"on":false,"power_w":null,"error":"timeout"}]}"""))
        assertEquals(5.5, l[0].powerW!!, 0.0)
        assertTrue(l[0].critical)
        assertFalse(l[1].reachable)
        assertNull(l[1].powerW)
        assertEquals("timeout", l[1].error)
    }

    @Test
    fun powerLabelOnlyWhenOnAndReachable() {
        assertEquals("120 W", PlugModel.powerLabel(heater))
        assertNull(PlugModel.powerLabel(heater.copy(on = false)))
        assertNull(PlugModel.powerLabel(gone))
    }

    @Test
    fun allOffKeepsCriticalOn() {
        val r = PlugModel.allOff(listOf(heater, nas, gone))
        assertFalse(r[0].on)
        assertTrue(r[1].on)
    }

    @Test
    fun hiddenOn404() {
        val c = ctl(Fake(listOf(heater), ApiException(404, "nope")))
        c.refresh()
        assertNull(c.state.value.plugs)
    }

    @Test
    fun switchIsOptimisticAndRollsBackOnFailure() {
        val f = Fake(listOf(heater))
        val c = ctl(f)
        c.refresh()
        c.set("Heater", false)
        assertFalse(c.state.value.plugs!![0].on)
        val bad = Fake(listOf(heater))
        val c2 = ctl(bad)
        c2.refresh()
        bad.failWith = ApiException(502, "unreachable")
        c2.set("Heater", false)
        assertTrue(c2.state.value.plugs!![0].on)
        assertEquals("unreachable", c2.state.value.error)
    }

    @Test
    fun criticalNeedsConfirmThenResendsWithConfirm() {
        val f = Fake(listOf(nas))
        val c = ctl(f)
        c.refresh()
        f.failWith = ApiException(409, "confirm")
        c.set("Server", false)
        assertEquals("Server", c.state.value.confirm)
        assertTrue(c.state.value.plugs!![0].on)
        f.failWith = null
        c.confirmOff()
        assertEquals(Triple("Server", false, true), f.calls.last())
        assertFalse(c.state.value.plugs!![0].on)
        assertNull(c.state.value.confirm)
    }

    @Test
    fun allOffViaControllerSwitchesNonCriticalOnly() = runBlocking {
        val f = Fake(listOf(heater, nas))
        val c = ctl(f)
        c.refresh()
        c.allOff()
        assertEquals(listOf(false, true), c.state.value.plugs!!.map { it.on })
    }
}

package io.github.jarvis.companion

import io.github.jarvis.companion.ui.tools.ToolPins
import io.github.jarvis.companion.ui.tools.ToolRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ToolRegistryTest {
    private fun ids(f: Map<String, Boolean>) = ToolRegistry.visible(f).map { it.id }

    @Test
    fun uniqueIds() = assertEquals(ToolRegistry.ALL.size, ToolRegistry.ALL.map { it.id }.toSet().size)

    @Test
    fun featureFilter() {
        val f = mapOf("kitchen" to true, "home" to false)
        assertTrue("shopping" in ids(f))
        assertFalse("home" in ids(f))
        assertTrue("status" in ids(f)) // no flag needed
        assertTrue(ToolRegistry.unavailable(f).any { it.id == "home" })
    }

    @Test
    fun learnHiddenUnlessFlagKnown() {
        assertFalse("learn" in ids(emptyMap()))
        assertTrue(ToolRegistry.unavailable(emptyMap()).none { it.id == "learn" })
        assertTrue(ToolRegistry.unavailable(mapOf("learning" to false)).any { it.id == "learn" })
        assertTrue("learn" in ids(mapOf("learning" to true)))
    }

    @Test
    fun defaultPinsFollowFeatures() {
        assertEquals(listOf("shopping", "home", "commute", "messages"), ToolPins.defaults(mapOf("kitchen" to true, "home" to true, "commute" to true, "messages" to true)))
        assertEquals(listOf("shopping"), ToolPins.defaults(mapOf("kitchen" to true)))
        assertEquals(listOf("home"), ToolPins.resolve(null, mapOf("home" to true)).map { it.id })
    }

    @Test
    fun pinUnpinMove() {
        var l = listOf("shopping", "home")
        l = ToolPins.pin(l, "todos")
        assertEquals(listOf("shopping", "home", "todos"), l)
        assertEquals(l, ToolPins.pin(l, "todos"))
        assertEquals(l, ToolPins.pin(l, "nope"))
        l = ToolPins.move(l, "todos", -2)
        assertEquals(listOf("todos", "shopping", "home"), l)
        assertEquals(l, ToolPins.move(l, "todos", -1))
        assertEquals(listOf("todos", "home"), ToolPins.unpin(l, "shopping"))
    }

    @Test
    fun pinLimit() {
        val full = ToolRegistry.ALL.take(ToolPins.MAX).map { it.id }
        assertEquals(full, ToolPins.pin(full, ToolRegistry.ALL.last().id))
    }

    @Test
    fun persistenceRoundTrip() {
        assertNull(ToolPins.decode(null))
        assertEquals(listOf("a", "b"), ToolPins.decode(ToolPins.encode(listOf("a", "b"))))
        assertEquals(emptyList<String>(), ToolPins.decode(ToolPins.encode(emptyList()))) // unpinned all stays empty, not default
    }

    @Test
    fun resolveSkipsUnavailableAndUnknown() {
        val r = ToolPins.resolve(listOf("home", "ghost", "shopping"), mapOf("kitchen" to true))
        assertEquals(listOf("shopping"), r.map { it.id })
    }
}

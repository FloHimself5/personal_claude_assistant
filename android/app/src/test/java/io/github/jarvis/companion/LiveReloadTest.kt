package io.github.jarvis.companion

import io.github.jarvis.companion.ui.LiveReload
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LiveReloadTest {
    private fun changed(vararg areas: String) = JSONObject("""{"areas": [${areas.joinToString(",") { "\"$it\"" }}]}""")

    @Test
    fun severalChangesAreOneReload() = runBlocking<Unit> {
        val seen = mutableListOf<Set<String>>()
        val live = LiveReload(this, { seen += it }, waitMs = 10, gapMs = 10)
        live.onChanged(changed("shopping"))
        live.onChanged(changed("mealplan", "shopping"))
        live.onChanged(JSONObject("{}"))
        delay(120)
        assertEquals(listOf(setOf("shopping", "mealplan")), seen)
        live.onChanged(changed("stock")) // and it works again afterwards
        delay(120)
        assertEquals(setOf("stock"), seen.last())
        live.onConnected()
        delay(120)
        assertEquals(LiveReload.ALL, seen.last())
    }

    @Test
    fun manyChangesInARowAreFewReloads() = runBlocking<Unit> {
        val seen = mutableListOf<Set<String>>()
        val live = LiveReload(this, { seen += it }, waitMs = 10, gapMs = 200)
        repeat(30) {
            live.onChanged(changed("shopping"))
            delay(10)
        }
        delay(400)
        assertTrue("${seen.size} reloads", seen.size in 2..4) // the first at once, the last one after the last change
    }

    @Test
    fun anAnswerThatCrossedAnOwnChangeIsNotUsed() = runBlocking<Unit> {
        val live = LiveReload(this, {}, waitMs = 10)
        val before = live.stamp()
        assertTrue(live.unchangedSince(before))
        live.writing { assertFalse(live.unchangedSince(live.stamp())) }
        assertFalse(live.unchangedSince(before)) // finished meanwhile: still older than the change
        assertTrue(live.unchangedSince(live.stamp()))
    }

    @Test
    fun waitsForAnOwnChangeOnItsWay() = runBlocking<Unit> {
        val seen = mutableListOf<Set<String>>()
        val live = LiveReload(this, { seen += it }, waitMs = 10, gapMs = 10)
        val answer = CompletableDeferred<Unit>()
        launch { live.writing { answer.await() } }
        live.onChanged(changed("shopping"))
        delay(120)
        assertEquals(0, seen.size)
        answer.complete(Unit)
        delay(120)
        assertEquals(listOf(setOf("shopping")), seen)
    }
}

package io.github.jarvis.companion

import io.github.jarvis.companion.ui.LiveReload
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test

class LiveReloadTest {
    private fun changed(vararg areas: String) = JSONObject("""{"areas": [${areas.joinToString(",") { "\"$it\"" }}]}""")

    @Test
    fun severalChangesAreOneReload() = runBlocking<Unit> {
        val seen = mutableListOf<Set<String>>()
        val live = LiveReload(this, { seen += it }, waitMs = 10)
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
    fun waitsForAnOwnChangeOnItsWay() = runBlocking<Unit> {
        val seen = mutableListOf<Set<String>>()
        val live = LiveReload(this, { seen += it }, waitMs = 10)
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

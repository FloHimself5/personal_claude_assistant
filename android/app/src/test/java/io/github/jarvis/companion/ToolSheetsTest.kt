package io.github.jarvis.companion

import io.github.jarvis.companion.data.HomeGroup
import io.github.jarvis.companion.data.HomeLight
import io.github.jarvis.companion.data.HomeLogic
import io.github.jarvis.companion.data.HomeScene
import io.github.jarvis.companion.data.HomeState
import io.github.jarvis.companion.data.MessagesLogic
import io.github.jarvis.companion.data.QuickAction
import io.github.jarvis.companion.data.QuickActions
import io.github.jarvis.companion.data.TodoRow
import io.github.jarvis.companion.data.TodosLogic
import io.github.jarvis.companion.ui.ToolSheet
import io.github.jarvis.companion.ui.tools.ToolAction
import io.github.jarvis.companion.ui.tools.ToolRegistry
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class ToolSheetsTest {
    @Test
    fun todosParseAndDue() {
        val rows = TodosLogic.parse(
            JSONObject("""{"items":[{"id":3,"text":"Call","due":"2026-12-08","done":false,"overdue":true,"today":false},{"id":4,"text":"Plants","due":null,"done":false}]}"""),
        )
        assertEquals(listOf(3, 4), rows.map { it.id })
        assertTrue(rows[0].overdue)
        assertNull(rows[1].due)
        assertEquals("08.12.", TodosLogic.dueLabel("2026-12-08"))
        assertEquals("08.12. 14:30", TodosLogic.dueLabel("2026-12-08 14:30"))
        assertEquals(listOf(4), TodosLogic.without(rows, 3).map { it.id })
        val d = LocalDate.of(2026, 12, 12)
        assertNull(TodosLogic.dueFor(0, d))
        assertEquals("2026-12-12", TodosLogic.dueFor(1, d))
        assertEquals("2026-12-13", TodosLogic.dueFor(2, d))
        val body = TodosLogic.addBody(" Milk ", "2026-12-12")
        assertEquals("Milk", body.getString("text"))
        assertEquals("2026-12-12", body.getString("due"))
        assertFalse(TodosLogic.addBody("x", null).has("due"))
        assertFalse(TodosLogic.canAdd("  "))
    }

    @Test
    fun messagesParseAndBody() {
        val v = MessagesLogic.parse(
            JSONObject("""{"message":{"person":"Robert","text":"Dinner?","at":"x","unread":true},"sent":{"person":"Robert","text":"Yes","at":"y"},"to":["Robert"]}"""),
        )
        assertEquals("Dinner?", v.received?.text)
        assertTrue(v.received!!.unread)
        assertEquals("Yes", v.sent?.text)
        assertEquals(listOf("Robert"), v.to)
        // an older server has neither "sent" nor "to"
        val old = MessagesLogic.parse(JSONObject("""{"message":null}"""))
        assertNull(old.received)
        assertTrue(old.to.isEmpty())
        assertFalse(MessagesLogic.sendBody(" Hi ", null).has("to"))
        assertEquals("Hi", MessagesLogic.sendBody(" Hi ", null).getString("text"))
        assertEquals("Robert", MessagesLogic.sendBody("Hi", "Robert").getString("to"))
        assertFalse(MessagesLogic.canSend(" "))
    }

    private fun light(id: String, on: Boolean, b: Int? = 80) = HomeLight(id, "Lamp $id", on, b, true, true, true)

    private fun scene(id: String, name: String, active: Boolean = false) = HomeScene(id, name, active)

    private val home = HomeState(
        groups = listOf(
            HomeGroup("r1", "room", "Living", "g1", true, 80, listOf(light("1", true, 60), light("2", false)), listOf(scene("s1", "Relax"), scene("s2", "Energize"), scene("s3", "Nightlight"))),
            HomeGroup("r2", "room", "Hall", "g2", false, null, listOf(light("3", false)), listOf(scene("s4", "Gedimmt"))),
        ),
        otherLights = listOf(light("4", true)),
        allGroupedLight = "g0",
        anyOn = true,
    )

    @Test
    fun allOffUsesTheAllGroupAndUndoRestoresWhatWasOn() {
        val off = HomeLogic.offBodies(home)
        assertEquals(1, off.size)
        assertEquals("g0", off[0].getString("id"))
        assertFalse(off[0].getBoolean("on"))
        val back = HomeLogic.restoreBodies(home)
        assertEquals(listOf("1", "4"), back.map { it.getString("id") })
        assertEquals(60, back[0].getInt("brightness"))
        assertTrue(back.all { it.getBoolean("on") && it.getString("type") == "light" })
        // without an "all" group: each room, and loose lights that are on
        val noAll = HomeLogic.offBodies(home.copy(allGroupedLight = null))
        assertEquals(listOf("g1", "g2", "4"), noAll.map { it.getString("id") })
    }

    @Test
    fun scenesSuggestedByTimeOfDay() {
        assertEquals(listOf("Energize"), HomeLogic.suggestions(home, 7).map { it.scene.name })
        assertEquals("Relax", HomeLogic.suggestions(home, 19).first().scene.name)
        assertTrue(HomeLogic.suggestions(home, 19).map { it.scene.name }.contains("Gedimmt"))
        assertEquals(listOf("Nightlight", "Gedimmt"), HomeLogic.suggestions(home, 23).map { it.scene.name })
        val active = home.copy(groups = home.groups.map { g -> g.copy(scenes = g.scenes.map { it.copy(active = it.name == "Relax") }) })
        assertFalse(HomeLogic.suggestions(active, 19).any { it.scene.name == "Relax" })
    }

    @Test
    fun appsToolsDoThingsDirectly() {
        fun action(id: String) = ToolRegistry.find(id)!!.action
        assertEquals(ToolAction.GoTab("today"), action("ask_today"))
        assertEquals(ToolAction.Sheet(ToolSheet.TODOS), action("todos"))
        assertEquals(ToolAction.Sheet(ToolSheet.MESSAGES), action("messages"))
        assertEquals(ToolAction.Sheet(ToolSheet.COMMUTE), action("commute"))
        assertEquals(ToolAction.LightsOff, action("lights_off"))
        assertEquals(ToolAction.Page("kitchen", 2, "cookable").kitchenView, (action("cook") as ToolAction.Page).kitchenView)
        assertEquals("scan", (action("scan") as ToolAction.Page).kitchenView)
        // nothing in the registry sends a chat message any more
        assertTrue(ToolRegistry.ALL.none { it.action is ToolAction.Send || it.action is ToolAction.Prefill })
    }

    @Test
    fun quickActionsOpenSheetsAndKeepRunNowOnLongPress() {
        val brief = QuickActions.DEFAULT.first { it.kind == QuickAction.Kind.SHEET }
        assertEquals(ToolSheet.BRIEFING, ToolSheet.of(brief.value))
        assertEquals("/routine run briefing", brief.longSend)
        assertTrue(QuickActions.DEFAULT.any { it.kind == QuickAction.Kind.TOOL && it.value == "todos" })
        assertTrue(QuickActions.DEFAULT.none { it.kind == QuickAction.Kind.SEND && it.value == "/todos" })
    }
}

package io.github.jarvis.companion.data

import org.json.JSONObject
import java.time.LocalDate

/** One open todo (`GET /todos`). [due] is `YYYY-MM-DD` or `YYYY-MM-DD HH:MM`. */
data class TodoRow(val id: Int, val text: String, val due: String?, val done: Boolean, val overdue: Boolean, val today: Boolean)

object TodosLogic {
    fun parse(o: JSONObject): List<TodoRow> {
        val a = o.optJSONArray("items") ?: return emptyList()
        return (0 until a.length()).mapNotNull { i ->
            a.optJSONObject(i)?.let {
                TodoRow(
                    it.optInt("id"), it.optString("text"), if (it.isNull("due")) null else it.optString("due").ifEmpty { null },
                    it.optBoolean("done"), it.optBoolean("overdue"), it.optBoolean("today"),
                )
            }
        }
    }

    /** The due date a quick chip stands for: 0 = none, 1 = today, 2 = tomorrow. */
    fun dueFor(choice: Int, today: LocalDate): String? = when (choice) {
        1 -> today.toString()
        2 -> today.plusDays(1).toString()
        else -> null
    }

    fun addBody(text: String, due: String?): JSONObject = JSONObject().put("text", text.trim()).apply { due?.let { put("due", it) } }

    fun canAdd(text: String) = text.isNotBlank()

    /** "12.12." or "12.12. 14:30" for a due string. */
    fun dueLabel(due: String): String {
        val day = due.take(10).split("-")
        if (day.size != 3) return due
        val time = due.drop(11).takeIf { it.length >= 5 }?.take(5)
        return "${day[2]}.${day[1]}." + (time?.let { " $it" } ?: "")
    }

    /** The list without [id] (ticked or deleted), shown at once while the request runs. */
    fun without(items: List<TodoRow>, id: Int) = items.filter { it.id != id }
}

/** `GET /messages/latest`: the last message received, the last one sent, and who can be written to. */
data class MessageLine(val person: String, val text: String, val at: String, val unread: Boolean = false)

data class MessagesView(val received: MessageLine?, val sent: MessageLine?, val to: List<String>)

object MessagesLogic {
    fun parse(o: JSONObject): MessagesView {
        fun line(x: JSONObject?) = x?.let { MessageLine(it.optString("person"), it.optString("text"), it.optString("at"), it.optBoolean("unread")) }
        val to = o.optJSONArray("to")
        return MessagesView(
            line(o.optJSONObject("message")), line(o.optJSONObject("sent")),
            (0 until (to?.length() ?: 0)).map { to!!.optString(it) },
        )
    }

    fun sendBody(text: String, to: String?): JSONObject = JSONObject().put("text", text.trim()).apply { if (!to.isNullOrBlank()) put("to", to) }

    fun canSend(text: String) = text.isNotBlank()
}

/** Pure rules for the Home tab's quick actions (all lights off with Undo, scene suggestions by time of day). */
object HomeLogic {
    /** Requests that switch every light off: the one "all" group, else each room's group and the loose lights. */
    fun offBodies(s: HomeState): List<JSONObject> {
        val all = s.allGroupedLight
        if (all != null) return listOf(lightBody("grouped_light", all, false, null))
        val groups = s.groups.map { it.groupedLight }.filter { it.isNotEmpty() }.map { lightBody("grouped_light", it, false, null) }
        return groups + s.otherLights.filter { it.on }.map { lightBody("light", it.id, false, null) }
    }

    /** Requests that put the lights that were on in [before] back (their brightness included). */
    fun restoreBodies(before: HomeState): List<JSONObject> {
        val lights = before.groups.flatMap { it.lights } + before.otherLights
        return lights.filter { it.on }.map { l -> lightBody("light", l.id, true, l.brightness.takeIf { l.dimmable }) }
    }

    private fun lightBody(type: String, id: String, on: Boolean, brightness: Int?): JSONObject =
        JSONObject().put("action", "light").put("type", type).put("id", id).put("on", on).apply { brightness?.let { put("brightness", it) } }

    enum class Period { MORNING, DAY, EVENING, NIGHT }

    fun period(hour: Int): Period = when (hour) {
        in 5..9 -> Period.MORNING
        in 10..16 -> Period.DAY
        in 17..21 -> Period.EVENING
        else -> Period.NIGHT
    }

    /** Scene name fragments (English and German Hue names) that fit a time of day, best first. */
    private fun keywords(p: Period): List<String> = when (p) {
        Period.MORNING -> listOf("energi", "bright", "hell", "concentrate", "konzentr")
        Period.DAY -> listOf("concentrate", "konzentr", "bright", "hell", "energi")
        Period.EVENING -> listOf("relax", "entspann", "read", "lesen", "dimmed", "gedimmt", "sunset")
        Period.NIGHT -> listOf("nightlight", "nachtlicht", "rest", "dimmed", "gedimmt")
    }

    data class Suggestion(val room: String, val scene: HomeScene)

    /** Up to [max] (room, scene) pairs that fit [hour]: one per keyword, active scenes skipped. */
    fun suggestions(s: HomeState, hour: Int, max: Int = 3): List<Suggestion> {
        val out = mutableListOf<Suggestion>()
        for (k in keywords(period(hour))) {
            val hit = s.groups.firstNotNullOfOrNull { g ->
                g.scenes.firstOrNull { !it.active && it.name.contains(k, ignoreCase = true) }?.let { Suggestion(g.name, it) }
            }
            if (hit != null && out.none { it.scene.id == hit.scene.id }) out += hit
            if (out.size >= max) break
        }
        return out
    }
}

package io.github.jarvis.companion.data

import org.json.JSONObject
import java.time.LocalTime

/** One lead line of the brief; [until] ("HH:MM") is when it stops being the one to show (leave-by, appointment). */
data class BriefLead(val text: String, val kind: String, val until: String?)

/** A todo of the brief's `todos` section (the focus top 3). */
data class BriefTodo(val id: Int, val text: String, val due: String?, val priority: Int, val project: String?, val overdue: Boolean)

/** One brief section; [icon] and [items] come with the sectioned card (empty for older servers). */
data class BriefSection(
    val key: String,
    val heading: String,
    val lines: List<String>,
    val why: String,
    val icon: String = "",
    val items: List<BriefTodo> = emptyList(),
)

data class BriefLeave(val time: String, val via: String, val delayMin: Int = 0)

/** `GET /briefing/today` (brief2 style): lead lines, sections with "why", the leave-by and the person's section modes. */
data class BriefHero(
    val leads: List<BriefLead>,
    val sections: List<BriefSection>,
    val closing: String,
    val edition: String,
    val leave: BriefLeave?,
    val prefs: Map<String, String>,
    val tomorrow: String?,
    val nextAt: String?,
    /** One line: the day and what matters most (sectioned card; "" on older servers). */
    val context: String = "",
    val switches: Map<String, Boolean> = emptyMap(),
)

/** `GET /briefing/prefs`: which sections can be switched, and their state. */
data class BriefSwitches(val keys: List<String>, val on: Map<String, Boolean>)

object BriefLogic {
    val MODES = listOf("normal" to "Show normally", "less" to "Show less", "notable" to "Only when notable", "off" to "Off")

    fun parse(json: String): BriefHero {
        val o = JSONObject(json)
        val leads = o.optJSONArray("leads")
        // a server with the sectioned card sends the old shape as card_sections; an older one has only `sections`
        val secs = o.optJSONArray("sections")?.takeIf { it.length() > 0 } ?: o.optJSONArray("card_sections")
        val prefs = o.optJSONObject("prefs")
        val leave = o.optJSONObject("leave_live") ?: o.optJSONObject("leave")
        return BriefHero(
            leads = (0 until (leads?.length() ?: 0)).mapNotNull {
                val l = leads!!.optJSONObject(it) ?: return@mapNotNull null
                BriefLead(l.optString("text"), l.optString("kind"), l.optString("until").ifEmpty { null })
            }.filter { it.text.isNotBlank() },
            sections = (0 until (secs?.length() ?: 0)).mapNotNull {
                val s = secs!!.optJSONObject(it) ?: return@mapNotNull null
                val lines = s.optJSONArray("lines")
                val items = s.optJSONArray("items")
                BriefSection(
                    s.optString("key"), s.optString("heading").ifEmpty { s.optString("title") },
                    (0 until (lines?.length() ?: 0)).map { i -> lines!!.optString(i) }, s.optString("why"),
                    icon = s.optString("icon"),
                    items = (0 until (items?.length() ?: 0)).mapNotNull { i -> items!!.optJSONObject(i)?.let(::todo) },
                )
            },
            closing = o.optString("closing"),
            edition = o.optString("edition"),
            leave = leave?.takeIf { it.optString("time").isNotEmpty() }?.let {
                BriefLeave(it.optString("time"), it.optString("via"), it.optInt("delay_min", 0))
            },
            prefs = prefs?.keys()?.asSequence()?.associateWith { prefs.optString(it) } ?: emptyMap(),
            tomorrow = o.optString("tomorrow").ifEmpty { null },
            nextAt = o.optString("next_at").ifEmpty { null },
            context = o.optString("context"),
            switches = boolMap(o.optJSONObject("switches")),
        )
    }

    private fun todo(t: JSONObject) = BriefTodo(
        t.optInt("id", -1), t.optString("text"), t.optString("due").ifEmpty { null },
        t.optInt("priority", 0), t.optString("project").ifEmpty { null }, t.optBoolean("overdue", false),
    )

    private fun boolMap(o: JSONObject?): Map<String, Boolean> =
        o?.keys()?.asSequence()?.associateWith { o.optBoolean(it) } ?: emptyMap()

    /** `GET /briefing/prefs`; an older server (no `switch_keys`) gives no switches. */
    fun parseSwitches(json: String): BriefSwitches {
        val o = JSONObject(json)
        val k = o.optJSONArray("switch_keys")
        return BriefSwitches((0 until (k?.length() ?: 0)).map { k!!.optString(it) }, boolMap(o.optJSONObject("switches")))
    }

    /** Sections to draw, in the server's order: empty ones (no lines, no items) never show; at most 3 lines each. */
    fun visible(h: BriefHero): List<BriefSection> =
        h.sections.filter { it.items.isNotEmpty() || it.lines.any { l -> l.isNotBlank() } }
            .map { it.copy(lines = it.lines.filter { l -> l.isNotBlank() }.take(3)) }

    /** The brief without a ticked todo (optimistic); a todos section left empty drops out of [visible]. */
    fun withoutTodo(h: BriefHero, id: Int): BriefHero =
        h.copy(sections = h.sections.map { s -> if (s.items.any { it.id == id }) s.copy(items = s.items.filter { it.id != id }) else s })

    /** The "Read it to me" button shows only when there is something to say. */
    fun canSpeak(text: String?): Boolean = !text.isNullOrBlank()

    /** Is [key] on? Unknown keys default to on, except chat. */
    fun isOn(sw: BriefSwitches, key: String): Boolean = sw.on[key] ?: (key != "chat")

    /** [sw] with [key] set to [on] (optimistic change; the same call undoes it). */
    fun withSwitch(sw: BriefSwitches, key: String, on: Boolean) = sw.copy(on = sw.on + (key to on))

    fun minutes(hhmm: String): Int? = runCatching { LocalTime.parse(hhmm).let { it.hour * 60 + it.minute } }.getOrNull()

    /** Leads still relevant at [now]: those without `until` or whose moment has not passed (then the next lead takes over). */
    fun active(h: BriefHero, now: LocalTime): List<BriefLead> {
        val n = now.hour * 60 + now.minute
        return h.leads.filter { l -> l.until == null || (minutes(l.until) ?: Int.MAX_VALUE) > n }
    }

    /** "in 23 min" / "now" for a lead with a moment ahead, else null. With [delay] the moment is shifted. */
    fun countdown(until: String?, now: LocalTime, delay: Int = 0): String? {
        val u = until?.let(::minutes) ?: return null
        val left = u + delay - (now.hour * 60 + now.minute)
        return when {
            left < 0 -> null
            left == 0 -> "now"
            left < 90 -> "in $left min"
            else -> null
        }
    }

    fun delayLabel(d: Int): String? = if (d == 0) null else "%+d min".format(d)

    fun modeLabel(mode: String?): String = MODES.firstOrNull { it.first == (mode ?: "normal") }?.second ?: "Show normally"
}

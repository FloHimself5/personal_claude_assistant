package io.github.jarvis.companion.data

import org.json.JSONObject
import java.time.LocalTime

/** One lead line of the brief; [until] ("HH:MM") is when it stops being the one to show (leave-by, appointment). */
data class BriefLead(val text: String, val kind: String, val until: String?)

data class BriefSection(val key: String, val heading: String, val lines: List<String>, val why: String)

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
)

object BriefLogic {
    val MODES = listOf("normal" to "Show normally", "less" to "Show less", "notable" to "Only when notable", "off" to "Off")

    fun parse(json: String): BriefHero {
        val o = JSONObject(json)
        val leads = o.optJSONArray("leads")
        val secs = o.optJSONArray("sections")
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
                BriefSection(
                    s.optString("key"), s.optString("heading"),
                    (0 until (lines?.length() ?: 0)).map { i -> lines!!.optString(i) }, s.optString("why"),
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
        )
    }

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

package io.github.jarvis.companion.widget

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.HomeState
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.parseJobs
import org.json.JSONObject

private fun JSONObject.str(key: String): String? = if (isNull(key) || !has(key)) null else optString(key).ifEmpty { null }

// ---- Commute (`GET /commute`) ----

data class CommuteCar(val minutes: Int, val trafficMin: Int, val km: Int, val leaveBy: String?)

data class CommuteTrain(val dep: String, val arr: String, val line: String, val changes: Int, val delayMin: Int, val minutes: Int)

data class CommuteData(
    val label: String,
    val active: Boolean,
    val until: String,
    val car: CommuteCar?,
    val trains: List<CommuteTrain>,
    val recommendation: String?,
)

fun parseCommute(o: JSONObject): CommuteData {
    val trains = o.optJSONArray("trains")
    return CommuteData(
        label = o.str("label") ?: "Commute",
        active = o.optBoolean("active"),
        until = o.str("until") ?: "10:00",
        car = o.optJSONObject("car")?.let {
            CommuteCar(it.optInt("minutes"), it.optInt("traffic_min"), it.optInt("km"), it.str("leave_by"))
        },
        trains = (0 until (trains?.length() ?: 0)).mapNotNull { i ->
            trains!!.optJSONObject(i)?.let {
                CommuteTrain(it.str("dep") ?: "?", it.str("arr") ?: "?", it.str("line") ?: "", it.optInt("changes"), it.optInt("delay_min"), it.optInt("minutes"))
            }
        },
        recommendation = o.str("recommendation"),
    )
}

/** Text of the commute layout of the Today widget (pure, unit-tested). */
object CommuteFormat {
    /** Weekday mornings only: the server says `active`, the local clock [nowHm] ("07:15") must still be before `until`. */
    fun show(d: CommuteData?, nowHm: String): Boolean =
        d != null && d.active && nowHm < d.until && (d.car != null || d.trains.isNotEmpty())

    /** "34 min" or "34 min · +6 traffic". */
    fun carLine(c: CommuteCar, s: Strings): String =
        s.get(R.string.w_commute_min, c.minutes) + if (c.trafficMin > 0) s.get(R.string.w_commute_traffic, c.trafficMin) else ""

    fun leaveChip(c: CommuteCar, s: Strings): String? = c.leaveBy?.let { s.get(R.string.w_commute_leave, it) }

    /** The first train that has not left yet, else the first listed. */
    fun nextTrain(trains: List<CommuteTrain>, nowHm: String): CommuteTrain? = trains.firstOrNull { it.dep >= nowHm } ?: trains.firstOrNull()

    /** "07:42 → 08:31 · S6". */
    fun trainLine(t: CommuteTrain): String = "${t.dep} → ${t.arr}" + if (t.line.isNotEmpty()) " · ${t.line}" else ""

    /** "+2 min" (alert) or "on time". */
    fun trainChip(t: CommuteTrain, s: Strings): Pair<String, Boolean> =
        if (t.delayMin > 0) s.get(R.string.w_commute_delay, t.delayMin) to true else s.get(R.string.w_commute_on_time) to false

    /** The next appointment under the divider: the first unfinished timed row. */
    fun nextAppointment(items: List<TodayItem>): TodayItem? = items.firstOrNull { !it.done && it.time != null }
}

// ---- Rooms + plugs (`GET /home`) ----

/** One row of the rooms widget; [kind] is `room` or `plug`. [pct] is the room's brightness, [watts] a plug's draw. */
data class RoomRow(val id: String, val kind: String, val name: String, val on: Boolean, val pct: Int?, val watts: Int?) {
    val plug get() = kind == "plug"
}

object RoomsLogic {
    fun rows(h: HomeState): List<RoomRow> =
        h.groups.map { RoomRow(it.groupedLight, "room", it.name, it.on, it.brightness, null) } +
            h.plugs.map { RoomRow(it.id, "plug", it.name, it.on, null, it.watts) }

    fun icon(r: RoomRow): String {
        if (r.plug) return "🔌"
        val n = r.name.lowercase()
        return when {
            listOf("living", "wohn", "lounge", "sofa").any(n::contains) -> "🛋"
            listOf("bed", "schlaf").any(n::contains) -> "🛏"
            listOf("kitchen", "küche", "kueche").any(n::contains) -> "🍳"
            listOf("bath", "bad").any(n::contains) -> "🛁"
            listOf("office", "büro", "buero", "study").any(n::contains) -> "💻"
            listOf("hall", "flur", "entry").any(n::contains) -> "🚪"
            listOf("garden", "garten", "terrace", "balkon").any(n::contains) -> "🌿"
            else -> "💡"
        }
    }

    /** "80%" / "on" / "off"; a plug shows its power ("850 W") while on. */
    fun value(r: RoomRow, s: Strings): String = when {
        !r.on -> s.get(R.string.w_off)
        r.plug -> r.watts?.let { s.get(R.string.w_watts, it) } ?: s.get(R.string.w_on)
        else -> r.pct?.let { s.get(R.string.ui_percent, it) } ?: s.get(R.string.w_on)
    }

    fun pill(r: RoomRow, s: Strings): String = s.get(if (r.on) R.string.w_pill_on else R.string.w_pill_off)

    /** The `POST /home` body that flips a row. */
    fun toggleBody(r: RoomRow): JSONObject =
        JSONObject().put("action", "light").put("type", if (r.plug) "plug" else "grouped_light").put("id", r.id).put("on", !r.on)

    /** Row height: the toggle needs a 48 dp touch target. */
    const val ROW_DP = 48

    fun slots(heightDp: Int): Int = ((heightDp - 14) / ROW_DP).coerceIn(1, 6)
}

// ---- Agents (`GET /jobs`) ----

data class AgentsSummary(val running: List<LiveJob>, val pending: Int)

object AgentsLogic {
    fun parse(json: String): AgentsSummary {
        val active = parseJobs(JSONObject(json)).filter { it.active }
        return AgentsSummary(active.filter { !it.needsYou }, active.count { it.needsYou })
    }

    /** "jobhunt · searching": the label and a short state word of the first running job. */
    fun line(a: AgentsSummary, s: Strings): String {
        val j = a.running.firstOrNull() ?: return s.get(if (a.pending > 0) R.string.w_agents_waiting else R.string.w_agents_none)
        return "${j.agent} · ${io.github.jarvis.companion.data.Jobs.state(j, s)}"
    }

    fun more(a: AgentsSummary, s: Strings): String? = (a.running.size - 1).takeIf { it > 0 }?.let { s.get(R.string.w_agents_more, it) }

    fun chip(a: AgentsSummary, s: Strings): String? = a.pending.takeIf { it > 0 }?.let { s.get(R.string.w_agents_pending, it) }
}

// ---- Latest message (`GET /messages/latest`) ----

data class LatestMessage(val person: String, val text: String, val unread: Boolean)

object MessageLogic {
    fun parse(json: String): LatestMessage? =
        JSONObject(json).optJSONObject("message")?.let { LatestMessage(it.str("person") ?: "?", it.str("text") ?: "", it.optBoolean("unread")) }

    fun snippet(t: String, max: Int = 60): String {
        val one = t.replace(Regex("\\s+"), " ").trim()
        return if (one.length <= max) one else one.take(max - 1).trimEnd() + "…"
    }
}

// ---- Parked car (`GET /car/parking`) ----

data class ParkedCar(val ts: Double, val address: String, val left: Boolean, val walkMin: Int?, val mapsUrl: String, val by: String? = null)

object ParkingLogic {
    fun parse(json: String): ParkedCar? =
        JSONObject(json).optJSONObject("spot")?.let {
            ParkedCar(it.optDouble("ts"), it.str("address") ?: "", it.optBoolean("left"), if (it.isNull("walk_min")) null else it.optInt("walk_min"), it.str("maps_url") ?: "", it.str("by"))
        }

    fun ago(tsSeconds: Double, nowMs: Long, s: Strings): String {
        val min = ((nowMs - (tsSeconds * 1000).toLong()).coerceAtLeast(0) / 60_000).toInt()
        return when {
            min < 1 -> s.get(R.string.w_ago_now)
            min < 60 -> s.get(R.string.w_ago_min, min)
            min < 24 * 60 -> s.get(R.string.w_ago_h, min / 60)
            else -> s.get(R.string.w_ago_d, min / (24 * 60))
        }
    }

    /** "Parked 2 h ago", "Last parked 2 h ago" while the car is in use; "Parked by Sam 2 h ago" (shared car). */
    fun title(p: ParkedCar, nowMs: Long, s: Strings): String {
        val ago = ago(p.ts, nowMs, s)
        return when {
            p.by != null -> s.get(if (p.left) R.string.w_park_last_by else R.string.w_park_by, p.by, ago)
            else -> s.get(if (p.left) R.string.w_park_last else R.string.w_park, ago)
        }
    }

    /** "Main St 1 · 6 min walk" (just the address when the position is unknown). */
    fun detail(p: ParkedCar, s: Strings): String =
        listOf(p.address, p.walkMin?.let { s.get(R.string.w_walk_min, it) }).filterNotNull().filter { it.isNotEmpty() }.joinToString(" · ")
}

// ---- Briefing (`GET /briefing/today`) ----

data class BriefingToday(val items: List<String>, val nextAt: String?)

object BriefingLogic {
    fun parse(json: String): BriefingToday {
        val o = JSONObject(json)
        val arr = o.optJSONArray("items")
        return BriefingToday((0 until (arr?.length() ?: 0)).map { arr!!.optString(it) }.filter { it.isNotBlank() }.take(3), o.str("next_at"))
    }

    fun empty(b: BriefingToday, s: Strings): String = s.get(R.string.w_brief_at, b.nextAt ?: "08:00")
}

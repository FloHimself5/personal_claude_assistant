package io.github.jarvis.companion.widget

import io.github.jarvis.companion.data.HomeState
import io.github.jarvis.companion.data.LiveJob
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
    fun carLine(c: CommuteCar): String = "${c.minutes} min" + if (c.trafficMin > 0) " · +${c.trafficMin} traffic" else ""

    fun leaveChip(c: CommuteCar): String? = c.leaveBy?.let { "leave $it" }

    /** The first train that has not left yet, else the first listed. */
    fun nextTrain(trains: List<CommuteTrain>, nowHm: String): CommuteTrain? = trains.firstOrNull { it.dep >= nowHm } ?: trains.firstOrNull()

    /** "07:42 → 08:31 · S6". */
    fun trainLine(t: CommuteTrain): String = "${t.dep} → ${t.arr}" + if (t.line.isNotEmpty()) " · ${t.line}" else ""

    /** "+2 min" (alert) or "on time". */
    fun trainChip(t: CommuteTrain): Pair<String, Boolean> = if (t.delayMin > 0) "+${t.delayMin} min" to true else "on time" to false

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
    fun value(r: RoomRow): String = when {
        !r.on -> "off"
        r.plug -> r.watts?.let { "$it W" } ?: "on"
        else -> r.pct?.let { "$it%" } ?: "on"
    }

    fun pill(r: RoomRow): String = if (r.on) "ON" else "OFF"

    /** The `POST /home` body that flips a row. */
    fun toggleBody(r: RoomRow): JSONObject =
        JSONObject().put("action", "light").put("type", if (r.plug) "plug" else "grouped_light").put("id", r.id).put("on", !r.on)

    fun slots(heightDp: Int): Int = ((heightDp - 14) / 34).coerceIn(1, 6)
}

// ---- Agents (`GET /jobs`) ----

data class AgentsSummary(val running: List<LiveJob>, val pending: Int)

object AgentsLogic {
    fun parse(json: String): AgentsSummary {
        val active = parseJobs(JSONObject(json)).filter { it.active }
        return AgentsSummary(active.filter { !it.needsYou }, active.count { it.needsYou })
    }

    /** "jobhunt · searching": the label and a short state word of the first running job. */
    fun line(s: AgentsSummary): String {
        val j = s.running.firstOrNull() ?: return if (s.pending > 0) "Waiting for you" else "No agents running"
        return "${j.agent} · ${io.github.jarvis.companion.data.Jobs.state(j)}"
    }

    fun more(s: AgentsSummary): String? = (s.running.size - 1).takeIf { it > 0 }?.let { "+$it more running" }

    fun chip(s: AgentsSummary): String? = s.pending.takeIf { it > 0 }?.let { "$it pending" }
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

    fun ago(tsSeconds: Double, nowMs: Long): String {
        val min = ((nowMs - (tsSeconds * 1000).toLong()).coerceAtLeast(0) / 60_000).toInt()
        return when {
            min < 1 -> "just now"
            min < 60 -> "$min min ago"
            min < 24 * 60 -> "${min / 60} h ago"
            else -> "${min / (24 * 60)} d ago"
        }
    }

    /** "Parked 2 h ago", "Last parked 2 h ago" while the car is in use; "Parked by Sam 2 h ago" (shared car). */
    fun title(p: ParkedCar, nowMs: Long): String =
        (if (p.left) "Last parked " else "Parked ") + (p.by?.let { "by $it " } ?: "") + ago(p.ts, nowMs)

    /** "Main St 1 · 6 min walk" (just the address when the position is unknown). */
    fun detail(p: ParkedCar): String =
        listOf(p.address, p.walkMin?.let { "$it min walk" }).filterNotNull().filter { it.isNotEmpty() }.joinToString(" · ")
}

// ---- Briefing (`GET /briefing/today`) ----

data class BriefingToday(val items: List<String>, val nextAt: String?)

object BriefingLogic {
    fun parse(json: String): BriefingToday {
        val o = JSONObject(json)
        val arr = o.optJSONArray("items")
        return BriefingToday((0 until (arr?.length() ?: 0)).map { arr!!.optString(it) }.filter { it.isNotBlank() }.take(3), o.str("next_at"))
    }

    fun empty(b: BriefingToday): String = "Briefing at ${b.nextAt ?: "08:00"}"
}

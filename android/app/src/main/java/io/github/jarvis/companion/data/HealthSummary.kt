package io.github.jarvis.companion.data

import org.json.JSONObject

/** `GET /health/summary`: every block is null when the server has no data for it. */
data class HealthSummary(
    val enabled: Boolean,
    val sleep: Sleep?,
    val steps: Steps?,
    val restingHr: RestingHr?,
    val weight: Weight?,
) {
    data class Sleep(val asOf: String, val lastMin: Int, val avg7Min: Int)
    data class Steps(val asOf: String, val today: Int?, val latest: Int, val avg7: Int, val avg30: Int)
    data class RestingHr(val asOf: String, val latest: Int, val avg7: Double?, val trend7: List<Int>)
    data class Weight(val asOf: String, val latestKg: Double, val change7Kg: Double?, val change30Kg: Double?)

    val hasData get() = sleep != null || steps != null || restingHr != null || weight != null
}

object HealthSummaryParse {
    fun summary(raw: String): HealthSummary = summary(JSONObject(raw))

    fun summary(o: JSONObject): HealthSummary {
        fun opt(k: String, d: JSONObject): Double? = if (!d.has(k) || d.isNull(k)) null else d.optDouble(k).takeIf { !it.isNaN() }
        return HealthSummary(
            enabled = o.optBoolean("enabled", true),
            sleep = o.optJSONObject("sleep")?.let {
                HealthSummary.Sleep(it.optString("as_of"), it.optInt("last_min"), it.optInt("avg7_min"))
            },
            steps = o.optJSONObject("steps")?.let {
                HealthSummary.Steps(it.optString("as_of"), opt("today", it)?.toInt(), it.optInt("latest"), it.optInt("avg7"), it.optInt("avg30"))
            },
            restingHr = o.optJSONObject("resting_hr")?.let {
                val t = it.optJSONArray("trend7")
                HealthSummary.RestingHr(it.optString("as_of"), it.optInt("latest"), opt("avg7", it), List(t?.length() ?: 0) { i -> t!!.optInt(i) })
            },
            weight = o.optJSONObject("weight")?.let {
                HealthSummary.Weight(it.optString("as_of"), it.optDouble("latest_kg"), opt("change7_kg", it), opt("change30_kg", it))
            },
        )
    }
}

/** Pure text helpers for the Health cards and the My day card. */
object HealthSummaryLogic {
    /** 430 -> "7h 10m" (the same in EN and DE). */
    fun duration(min: Int) = if (min % 60 == 0) "${min / 60}h" else "${min / 60}h ${min % 60}m"

    fun count(n: Int) = "%,d".format(java.util.Locale.ROOT, n)

    fun signed(v: Double) = (if (v > 0) "+" else if (v < 0) "−" else "") + "%.1f".format(java.util.Locale.ROOT, kotlin.math.abs(v))

    /** The My day card: sleep as the big value when there is any, else steps; the second is the steps line. Null when neither exists. */
    fun dayValue(s: HealthSummary): Pair<String, String?>? {
        val steps = s.steps?.let { count(it.today ?: it.latest) }
        return when {
            s.sleep != null -> duration(s.sleep.lastMin) to steps
            steps != null -> steps to null
            else -> null
        }
    }
}

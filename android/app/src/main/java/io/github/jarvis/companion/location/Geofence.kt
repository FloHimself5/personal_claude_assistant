package io.github.jarvis.companion.location

import kotlin.math.asin
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/** A saved place (server zone): a named circle. */
data class Zone(val name: String, val lat: Double, val lon: Double, val radiusM: Double)

data class ZoneTransition(val zone: String, val enter: Boolean)

/**
 * In-app geofencing (no Play services): on every fix, compare the distance to each zone. Entering needs
 * the fix inside the radius; leaving needs it beyond radius + hysteresis, so a fix jittering at the edge
 * doesn't flap. Fixes worse than [MAX_ACC_M] change nothing.
 */
object Geofence {
    const val MAX_ACC_M = 250.0
    private const val EARTH_M = 6_371_000.0

    fun distanceM(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val p1 = Math.toRadians(lat1)
        val p2 = Math.toRadians(lat2)
        val dp = p2 - p1
        val dl = Math.toRadians(lon2 - lon1)
        val a = sin(dp / 2) * sin(dp / 2) + cos(p1) * cos(p2) * sin(dl / 2) * sin(dl / 2)
        return 2 * EARTH_M * asin(min(1.0, sqrt(a)))
    }

    fun hysteresisM(radiusM: Double): Double = max(30.0, radiusM * 0.2)

    /** Returns the new set of zones we are in and the transitions (leaves first, then enters). */
    fun evaluate(
        zones: List<Zone>,
        inside: Set<String>,
        lat: Double,
        lon: Double,
        accM: Double?,
    ): Pair<Set<String>, List<ZoneTransition>> {
        val known = zones.associateBy { it.name }
        val kept = inside.filterTo(LinkedHashSet()) { it in known } // deleted zones are dropped silently
        if (accM != null && accM > MAX_ACC_M) return kept to emptyList()
        val after = LinkedHashSet<String>()
        val left = mutableListOf<ZoneTransition>()
        val entered = mutableListOf<ZoneTransition>()
        for (z in zones) {
            val d = distanceM(lat, lon, z.lat, z.lon)
            val wasIn = z.name in kept
            val isIn = if (wasIn) d <= z.radiusM + hysteresisM(z.radiusM) else d <= z.radiusM
            if (isIn) after += z.name
            if (wasIn && !isIn) left += ZoneTransition(z.name, enter = false)
            if (!wasIn && isIn) entered += ZoneTransition(z.name, enter = true)
        }
        return after to (left + entered)
    }
}

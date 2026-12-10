package io.github.jarvis.companion.location

import android.content.Context
import android.location.Location
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.roundToInt

/** OwnTracks-compatible JSON messages (https://owntracks.org/booklet/tech/json/). */
object Payloads {
    fun tid(deviceName: String?): String {
        val letters = (deviceName ?: "").filter { it.isLetterOrDigit() }.uppercase()
        return letters.take(2).padEnd(2, 'J')
    }

    fun location(ctx: Context, loc: Location, trigger: String?, inside: Set<String>, tid: String): String {
        val o = JSONObject()
            .put("_type", "location")
            .put("lat", loc.latitude)
            .put("lon", loc.longitude)
            .put("tst", loc.time / 1000)
            .put("tid", tid)
            .put("conn", conn(ctx))
        if (loc.hasAccuracy()) o.put("acc", loc.accuracy.roundToInt())
        if (loc.hasAltitude()) o.put("alt", loc.altitude.roundToInt())
        if (loc.hasSpeed()) o.put("vel", (loc.speed * 3.6).roundToInt().coerceIn(0, 2000))
        battery(ctx)?.let { o.put("batt", it) }
        trigger?.let { o.put("t", it) }
        if (inside.isNotEmpty()) o.put("inregions", JSONArray(inside.toList()))
        return o.toString()
    }

    fun transition(loc: Location, t: ZoneTransition, tid: String): String {
        val tst = loc.time / 1000
        val o = JSONObject()
            .put("_type", "transition")
            .put("event", if (t.enter) "enter" else "leave")
            .put("desc", t.zone)
            .put("lat", loc.latitude)
            .put("lon", loc.longitude)
            .put("tst", tst)
            .put("wtst", tst)
            .put("t", "c")
            .put("tid", tid)
        if (loc.hasAccuracy()) o.put("acc", loc.accuracy.roundToInt())
        return o.toString()
    }

    private fun battery(ctx: Context): Int? {
        val bm = ctx.getSystemService(BatteryManager::class.java) ?: return null
        return bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY).takeIf { it in 0..100 }
    }

    private fun conn(ctx: Context): String {
        val cm = ctx.getSystemService(ConnectivityManager::class.java) ?: return "o"
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return "o"
        return when {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "w"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "m"
            else -> "w"
        }
    }
}

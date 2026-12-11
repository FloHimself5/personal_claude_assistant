package io.github.jarvis.companion.location

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.location.Location
import android.location.LocationManager
import android.os.Build
import android.util.Log
import io.github.jarvis.companion.data.TokenStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Zones-only mode: one platform proximity alert per saved place (no foreground service, no notification,
 * no Play services). The system wakes [ZoneReceiver] on enter/exit, which posts the transition.
 */
object ZoneWatcher {
    private const val TAG = "JarvisZones"
    private const val EXTRA_ZONE = "zone"

    private fun pending(ctx: Context, index: Int, zone: String): PendingIntent {
        val i = Intent(ctx, ZoneReceiver::class.java).setAction("io.github.jarvis.companion.ZONE.$index").putExtra(EXTRA_ZONE, zone)
        // mutable: the system adds KEY_PROXIMITY_ENTERING to the intent
        return PendingIntent.getBroadcast(ctx, index, i, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE)
    }

    @SuppressLint("MissingPermission")
    @Suppress("DEPRECATION")
    fun register(ctx: Context) {
        val lm = ctx.getSystemService(LocationManager::class.java) ?: return
        val prefs = ctx.getSharedPreferences("zone_alerts", Context.MODE_PRIVATE)
        unregister(ctx)
        val zones = LocationSettings.get(ctx).state.value.zones.take(MAX_ALERTS)
        try {
            zones.forEachIndexed { i, z ->
                lm.addProximityAlert(z.lat, z.lon, z.radiusM.toFloat().coerceAtLeast(100f), -1, pending(ctx, i, z.name))
            }
            prefs.edit().putInt("n", zones.size).apply { zones.forEachIndexed { i, z -> putString("name$i", z.name) } }.apply()
        } catch (e: SecurityException) {
            Log.w(TAG, "no location permission for zone alerts: $e")
        }
    }

    @SuppressLint("MissingPermission")
    @Suppress("DEPRECATION")
    fun unregister(ctx: Context) {
        val lm = ctx.getSystemService(LocationManager::class.java) ?: return
        val prefs = ctx.getSharedPreferences("zone_alerts", Context.MODE_PRIVATE)
        for (i in 0 until prefs.getInt("n", 0)) {
            runCatching { lm.removeProximityAlert(pending(ctx, i, prefs.getString("name$i", "") ?: "")) }
        }
        prefs.edit().putInt("n", 0).apply()
    }

    private const val MAX_ALERTS = 50

    internal fun zoneOf(i: Intent): String? = i.getStringExtra(EXTRA_ZONE)
}

class ZoneReceiver : BroadcastReceiver() {
    @SuppressLint("MissingPermission")
    override fun onReceive(context: Context, intent: Intent) {
        val zone = ZoneWatcher.zoneOf(intent) ?: return
        val entering = intent.getBooleanExtra(LocationManager.KEY_PROXIMITY_ENTERING, true)
        val pending = goAsync()
        CoroutineScope(Dispatchers.Default).launch {
            try {
                val settings = LocationSettings.get(context)
                if (settings.state.value.paused) return@launch
                val z = settings.state.value.zones.firstOrNull { it.name == zone }
                val lm = context.getSystemService(LocationManager::class.java)
                val loc = withTimeoutOrNull(15_000) { lm?.let { lastFix(it) } }
                    ?: Location("zone").apply { if (z != null) { latitude = z.lat; longitude = z.lon }; time = System.currentTimeMillis() }
                val tid = Payloads.tid(TokenStore(context).deviceName)
                val inside = settings.state.value.inside.let { if (entering) it + zone else it - zone }
                settings.queue.add(Payloads.transition(loc, ZoneTransition(zone, entering), tid))
                settings.recordFix(loc.time, loc.latitude, loc.longitude, if (loc.hasAccuracy()) loc.accuracy else null, inside)
                settings.queueChanged()
                Uploader.flush(context)
            } finally {
                pending.finish()
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun lastFix(lm: LocationManager): Location? =
        listOf(LocationManager.FUSED_PROVIDER.takeIf { Build.VERSION.SDK_INT >= 31 }, LocationManager.NETWORK_PROVIDER, LocationManager.GPS_PROVIDER)
            .filterNotNull().mapNotNull { runCatching { lm.getLastKnownLocation(it) }.getOrNull() }.maxByOrNull { it.time }
}

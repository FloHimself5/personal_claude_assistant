package io.github.jarvis.companion.location

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.location.LocationRequest
import android.os.Build
import android.os.IBinder
import android.os.Looper
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.data.TokenStore
import io.github.jarvis.companion.notify.ConnectionController
import io.github.jarvis.companion.notify.EventStream
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Foreground service (type location) that reports the position with the platform LocationManager
 * (fused provider on API 31+ when present, else network/GPS; no Play services), runs in-app geofencing
 * against the server's saved places, queues messages and uploads them with retry/backoff.
 */
class TrackerService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private lateinit var lm: LocationManager
    private lateinit var settings: LocationSettings
    private var registeredMode: TrackMode? = null
    private var retryJob: Job? = null
    private var backoffMs = MIN_BACKOFF_MS
    private var stopAfterSend = false

    private val listener = LocationListener { loc -> onFix(loc, null) }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        lm = getSystemService(LocationManager::class.java)
        settings = LocationSettings.get(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) { // the notification's "Stoppen": back to zones-only
            settings.setMode(TrackMode.ZONES)
            stopSelf()
            LocationController.apply(this)
            return START_NOT_STICKY
        }
        if (!goForeground()) {
            stopSelf()
            return START_NOT_STICKY
        }
        settings.setRunning(true)
        val tracking = LocationController.shouldRun(this)
        if (tracking && ConnectionController.wanted(this)) EventStream.acquire(this, ConnectionController.LOCATION_HOLDER)
        when (intent?.action) {
            ACTION_SEND_NOW -> {
                stopAfterSend = !tracking
                if (tracking) register()
                currentFix()
            }
            else -> if (tracking) register() else {
                stopSelf()
                return START_NOT_STICKY
            }
        }
        scope.launch {
            if (settings.state.value.zones.isEmpty() || System.currentTimeMillis() - settings.zonesFetchedMs > 3600_000L) {
                Uploader.refreshZones(this@TrackerService)
            }
            flush()
        }
        return START_STICKY
    }

    private fun goForeground(): Boolean = try {
        ServiceCompat.startForeground(
            this, NOTIFICATION_ID, notification(),
            if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION else 0,
        )
        true
    } catch (e: Exception) { // missing location permission, or not allowed from the background
        Log.w(TAG, "cannot start foreground location service: $e")
        false
    }

    private fun notification(): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        nm.deleteNotificationChannel(OLD_CHANNEL) // the old LOW channel showed a status-bar icon and a banner
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, "Standort (still)", NotificationManager.IMPORTANCE_MIN).apply {
                    description = "Pflichthinweis von Android, solange der Standort laufend gesendet wird"
                    setShowBadge(false)
                },
            )
        }
        val stop = PendingIntent.getService(
            this, 1, Intent(this, TrackerService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_mylocation)
            .setContentTitle(io.github.jarvis.companion.ui.AppLocale.wrap(this).getString(io.github.jarvis.companion.R.string.nf_location_active))
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setOngoing(true)
            .setSilent(true)
            .addAction(0, io.github.jarvis.companion.ui.AppLocale.wrap(this).getString(io.github.jarvis.companion.R.string.nf_stop), stop)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_DEFERRED)
            .build()
    }

    // ---- location updates ----

    private fun provider(highAccuracy: Boolean): String? {
        if (Build.VERSION.SDK_INT >= 31 && lm.hasProvider(LocationManager.FUSED_PROVIDER)) return LocationManager.FUSED_PROVIDER
        val order = if (highAccuracy) {
            listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)
        } else {
            listOf(LocationManager.NETWORK_PROVIDER, LocationManager.GPS_PROVIDER)
        }
        return order.firstOrNull { runCatching { lm.isProviderEnabled(it) }.getOrDefault(false) }
    }

    @SuppressLint("MissingPermission") // checked in LocationController.shouldRun / hasForeground
    private fun register() {
        val mode = settings.state.value.mode
        if (mode == registeredMode) return
        lm.removeUpdates(listener)
        registeredMode = mode
        val provider = provider(mode.highAccuracy)
        if (provider == null) {
            Log.w(TAG, "no location provider enabled")
            return
        }
        try {
            if (Build.VERSION.SDK_INT >= 31) {
                val req = LocationRequest.Builder(mode.intervalMs)
                    .setMinUpdateDistanceMeters(mode.distanceM)
                    .setMinUpdateIntervalMillis(mode.intervalMs / 3)
                    .setQuality(
                        if (mode.highAccuracy) LocationRequest.QUALITY_HIGH_ACCURACY
                        else LocationRequest.QUALITY_BALANCED_POWER_ACCURACY,
                    )
                    .build()
                lm.requestLocationUpdates(provider, req, mainExecutor, listener)
            } else {
                lm.requestLocationUpdates(provider, mode.intervalMs, mode.distanceM, listener, Looper.getMainLooper())
                if (mode.highAccuracy && provider == LocationManager.GPS_PROVIDER &&
                    lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER)
                ) {
                    lm.requestLocationUpdates(
                        LocationManager.NETWORK_PROVIDER, mode.intervalMs, mode.distanceM, listener, Looper.getMainLooper(),
                    )
                }
            }
            Log.i(TAG, "tracking: ${mode.label} via $provider")
        } catch (e: SecurityException) {
            Log.w(TAG, "location permission missing: $e")
            registeredMode = null
        }
    }

    @SuppressLint("MissingPermission")
    private fun currentFix() {
        val provider = provider(highAccuracy = true) ?: return finishSend()
        try {
            if (Build.VERSION.SDK_INT >= 30) {
                lm.getCurrentLocation(provider, null, mainExecutor) { loc ->
                    if (loc != null) onFix(loc, "u") else lastKnown(provider)?.let { onFix(it, "u") } ?: finishSend()
                }
            } else {
                lastKnown(provider)?.let { onFix(it, "u") } ?: finishSend()
            }
        } catch (e: SecurityException) {
            finishSend()
        }
    }

    @SuppressLint("MissingPermission")
    private fun lastKnown(provider: String): Location? = runCatching { lm.getLastKnownLocation(provider) }.getOrNull()

    private fun onFix(loc: Location, trigger: String?) {
        val s = settings.state.value
        if (s.paused) return finishSend()
        val last = s.lastFixMs
        // Two providers (pre-31) can deliver the same moment twice; keep only newer fixes.
        if (trigger == null && last != null && loc.time <= last) return
        val acc = if (loc.hasAccuracy()) loc.accuracy else null
        val (inside, transitions) = Geofence.evaluate(s.zones, s.inside, loc.latitude, loc.longitude, acc?.toDouble())
        val tid = Payloads.tid(TokenStore(this).deviceName)
        transitions.forEach { settings.queue.add(Payloads.transition(loc, it, tid)) }
        settings.queue.add(Payloads.location(this, loc, trigger, inside, tid))
        settings.recordFix(loc.time, loc.latitude, loc.longitude, acc, inside)
        settings.queueChanged()
        scope.launch {
            flush()
            if (trigger == "u") finishSend()
        }
    }

    private fun finishSend() {
        if (stopAfterSend) {
            stopAfterSend = false
            stopSelf()
        }
    }

    // ---- upload with backoff ----

    private suspend fun flush() {
        retryJob?.cancel()
        when (val r = Uploader.flush(this)) {
            Uploader.Result.Done -> backoffMs = MIN_BACKOFF_MS
            Uploader.Result.More -> retryIn(65_000)
            is Uploader.Result.Failed -> if (!r.permanent) {
                retryIn(backoffMs)
                backoffMs = (backoffMs * 2).coerceAtMost(MAX_BACKOFF_MS)
            }
        }
    }

    private fun retryIn(ms: Long) {
        retryJob = scope.launch {
            delay(ms)
            flush()
        }
    }

    override fun onDestroy() {
        lm.removeUpdates(listener)
        registeredMode = null
        settings.setRunning(false)
        scope.cancel()
        EventStream.release(ConnectionController.LOCATION_HOLDER)
        ConnectionController.apply(this, locationRunning = false) // hand the event connection to the dedicated service if wanted
        super.onDestroy()
    }

    companion object {
        const val ACTION_START = "io.github.jarvis.companion.location.START"
        const val ACTION_STOP = "io.github.jarvis.companion.location.STOP"
        const val ACTION_SEND_NOW = "io.github.jarvis.companion.location.SEND_NOW"
        private const val TAG = "JarvisLocation"
        private const val CHANNEL = "location_min"
        private const val OLD_CHANNEL = "location"
        private const val NOTIFICATION_ID = 7
        private const val MIN_BACKOFF_MS = 60_000L
        private const val MAX_BACKOFF_MS = 30 * 60_000L
    }
}

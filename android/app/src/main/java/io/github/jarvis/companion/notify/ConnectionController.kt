package io.github.jarvis.companion.notify

import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.location.LocationController
import io.github.jarvis.companion.location.Uploader

/**
 * Decides who keeps the background event connection open: the location foreground service when location
 * sharing runs (one ongoing notification), else the dedicated [EventService]; nobody when it is switched off.
 */
object ConnectionController {
    const val LOCATION_HOLDER = "location"

    fun wanted(ctx: Context) = NotifySettings.get(ctx).enabled && Uploader.api(ctx) != null

    /** [locationRunning]: whether the location foreground service runs (or is being started) now. */
    fun apply(ctx: Context, locationRunning: Boolean = LocationController.shouldRun(ctx)) {
        val svc = Intent(ctx, EventService::class.java)
        if (!wanted(ctx)) {
            ctx.stopService(svc)
            EventStream.releaseAll()
            return
        }
        if (locationRunning) { // the location service keeps the process alive
            EventStream.acquire(ctx, LOCATION_HOLDER)
            ctx.stopService(svc)
            return
        }
        try {
            ContextCompat.startForegroundService(ctx, svc)
        } catch (e: Exception) { // not allowed from the background right now; the next app start retries
            Log.w("JarvisEvents", "could not start the connection service: $e")
        }
    }
}

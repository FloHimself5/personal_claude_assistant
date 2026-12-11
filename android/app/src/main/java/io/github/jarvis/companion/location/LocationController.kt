package io.github.jarvis.companion.location

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.PowerManager
import android.util.Log
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.notify.ConnectionController

/** Starts/stops the tracking service and answers permission questions for the UI. */
object LocationController {
    fun hasForeground(ctx: Context) = granted(ctx, Manifest.permission.ACCESS_FINE_LOCATION) ||
        granted(ctx, Manifest.permission.ACCESS_COARSE_LOCATION)

    fun hasBackground(ctx: Context) = granted(ctx, Manifest.permission.ACCESS_BACKGROUND_LOCATION)

    fun hasNotifications(ctx: Context) =
        Build.VERSION.SDK_INT < 33 || granted(ctx, Manifest.permission.POST_NOTIFICATIONS)

    fun ignoresBatteryOptimizations(ctx: Context): Boolean =
        ctx.getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(ctx.packageName) == true

    private fun granted(ctx: Context, p: String) =
        ContextCompat.checkSelfPermission(ctx, p) == PackageManager.PERMISSION_GRANTED

    /** Full tracking needs the (silent) foreground service; zones-only does not. */
    fun shouldRun(ctx: Context): Boolean {
        val s = LocationSettings.get(ctx).state.value
        return s.mode in TrackModes.FULL && !s.paused && hasForeground(ctx) && Uploader.api(ctx) != null
    }

    private fun zonesOnly(ctx: Context): Boolean {
        val s = LocationSettings.get(ctx).state.value
        return s.mode == TrackMode.ZONES && !s.paused && hasForeground(ctx) && hasBackground(ctx) && Uploader.api(ctx) != null
    }

    /** Starts (or re-configures) the service when tracking should run, otherwise stops it. */
    fun apply(ctx: Context) {
        val run = shouldRun(ctx)
        if (run) send(ctx, TrackerService.ACTION_START) else stop(ctx)
        if (zonesOnly(ctx)) ZoneWatcher.register(ctx) else ZoneWatcher.unregister(ctx)
        ConnectionController.apply(ctx, run)
    }

    fun sendNow(ctx: Context) {
        if (hasForeground(ctx)) send(ctx, TrackerService.ACTION_SEND_NOW)
    }

    fun stop(ctx: Context) {
        ctx.stopService(Intent(ctx, TrackerService::class.java))
    }

    private fun send(ctx: Context, action: String) {
        try {
            ContextCompat.startForegroundService(ctx, Intent(ctx, TrackerService::class.java).setAction(action))
        } catch (e: Exception) { // e.g. ForegroundServiceStartNotAllowedException from the background
            Log.w("JarvisLocation", "could not start location service: $e")
        }
    }
}

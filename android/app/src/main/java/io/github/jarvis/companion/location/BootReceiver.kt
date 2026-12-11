package io.github.jarvis.companion.location

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import io.github.jarvis.companion.notify.ConnectionController

/** Restarts tracking (when "Start on boot" is on) and the background event connection after a reboot or update. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val track = LocationSettings.get(context).state.value.startOnBoot && LocationController.shouldRun(context)
        if (track || LocationSettings.get(context).state.value.mode == TrackMode.ZONES) LocationController.apply(context)
        ConnectionController.apply(context, locationRunning = track)
    }
}

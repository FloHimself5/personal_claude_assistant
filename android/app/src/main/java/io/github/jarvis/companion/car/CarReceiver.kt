package io.github.jarvis.companion.car

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.os.Build
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.core.content.ContextCompat

/**
 * Manifest-registered: wakes only on the chosen car's Bluetooth connect/disconnect (no polling). On
 * disconnect it takes ONE fresh fix (no continuous tracking), then hands off to [CarWork] for the upload.
 */
class CarReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val device = if (Build.VERSION.SDK_INT >= 33) {
            intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE, BluetoothDevice::class.java)
        } else {
            @Suppress("DEPRECATION") intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE)
        }
        val kind = CarFilter.kind(intent.action, device?.address, CarSettings(context).address) ?: return
        val ts = System.currentTimeMillis() / 1000
        DriveMode.set(context, kind == CarEventKind.CONNECTED)
        if (kind == CarEventKind.CONNECTED) {
            runCatching { io.github.jarvis.companion.notify.Notifier.offerDrive(context) }
            CarWork.enqueue(context, kind, ts, null)
            return
        }
        val pending = goAsync()
        oneFix(context) { fix ->
            try {
                CarWork.enqueue(context, kind, ts, fix)
            } finally {
                pending.finish()
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun oneFix(context: Context, done: (Location?) -> Unit) {
        val fine = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
        val coarse = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
        if (!fine && !coarse) return done(null)
        val lm = context.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        val provider = listOf(LocationManager.FUSED_PROVIDER, LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)
            .firstOrNull { runCatching { lm.isProviderEnabled(it) }.getOrDefault(false) }
        val last = provider?.let { runCatching { lm.getLastKnownLocation(it) }.getOrNull() }
        if (provider == null || Build.VERSION.SDK_INT < 30) return done(last)
        val main = ContextCompat.getMainExecutor(context)
        val handler = Handler(Looper.getMainLooper())
        val cancel = CancellationSignal()
        var finished = false
        val finish = { l: Location? ->
            if (!finished) {
                finished = true
                done(l ?: last)
            }
        }
        // the receiver lives ~10 s: give the fix 8 s, then use the last known one
        handler.postDelayed({ cancel.cancel(); finish(null) }, 8_000)
        try {
            lm.getCurrentLocation(provider, cancel, main) { loc -> handler.removeCallbacksAndMessages(null); finish(loc) }
        } catch (e: Exception) {
            Log.i("JarvisCar", "fix failed: ${e.message}")
            finish(null)
        }
    }
}

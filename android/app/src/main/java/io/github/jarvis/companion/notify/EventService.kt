package io.github.jarvis.companion.notify

import io.github.jarvis.companion.R

import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import io.github.jarvis.companion.MainActivity

/** Lightweight foreground service that keeps [EventStream] open while location sharing is off. */
class EventService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        Notifier.ensureChannels(this)
        val open = PendingIntent.getActivity(this, 1, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val spec = ConnectionNotificationLogic.spec(NotifySettings.get(this).quietNotification)
        val res = io.github.jarvis.companion.ui.AppLocale.wrap(this)
        val n = NotificationCompat.Builder(this, spec.channelId)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(res.getString(R.string.nf_connected))
            .apply { if (spec.showText) setContentText(res.getString(R.string.nf_connected_sub)) }
            .setContentIntent(open)
            .setOngoing(true)
            .setSilent(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setShowWhen(spec.showTime)
            .setVisibility(if (spec.secret) NotificationCompat.VISIBILITY_SECRET else NotificationCompat.VISIBILITY_PRIVATE)
            .build()
        try {
            ServiceCompat.startForeground(
                this, NOTIFICATION_ID, n,
                if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0,
            )
        } catch (e: Exception) {
            Log.w("JarvisEvents", "cannot start the connection service: $e")
            stopSelf()
            return START_NOT_STICKY
        }
        EventStream.acquire(this, HOLDER)
        return START_STICKY
    }

    override fun onDestroy() {
        EventStream.release(HOLDER)
        super.onDestroy()
    }

    companion object {
        const val HOLDER = "service"
        private const val NOTIFICATION_ID = 8
    }
}

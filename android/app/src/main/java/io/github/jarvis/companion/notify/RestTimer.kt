package io.github.jarvis.companion.notify

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.AppLocale

/**
 * Rest timer between sets: a silent lock-screen countdown while resting, then one gentle buzz ("Rest over").
 * Runs in the app process (the gym session keeps the app alive); a new tick restarts it.
 */
object RestTimer {
    private const val COUNTDOWN = "rest_timer"
    private const val DONE = "rest_done"
    private const val ID = 7301
    private val handler = Handler(Looper.getMainLooper())
    private var pending: Runnable? = null

    private fun channels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        val s = AppLocale.wrap(ctx)
        if (nm.getNotificationChannel(COUNTDOWN) == null) {
            nm.createNotificationChannel(
                NotificationChannel(COUNTDOWN, s.getString(R.string.ui_wo_rest_channel), NotificationManager.IMPORTANCE_LOW).apply {
                    setSound(null, null); enableVibration(false)
                },
            )
        }
        if (nm.getNotificationChannel(DONE) == null) {
            nm.createNotificationChannel(
                NotificationChannel(DONE, s.getString(R.string.ui_wo_rest_done_channel), NotificationManager.IMPORTANCE_DEFAULT).apply {
                    setSound(null, null); enableVibration(true); vibrationPattern = longArrayOf(0, 180, 120, 180)
                },
            )
        }
    }

    private fun open(ctx: Context) = PendingIntent.getActivity(ctx, ID, Intent(ctx, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)

    @android.annotation.SuppressLint("MissingPermission")
    fun start(ctx: Context, endMs: Long, seconds: Int) {
        val app = ctx.applicationContext
        val s = AppLocale.wrap(app)
        runCatching {
            channels(app)
            val n = NotificationCompat.Builder(app, COUNTDOWN)
                .setSmallIcon(R.drawable.ic_stat_jarvis)
                .setContentTitle(s.getString(R.string.ui_wo_resting))
                .setUsesChronometer(true)
                .setChronometerCountDown(true)
                .setWhen(endMs)
                .setShowWhen(true)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setTimeoutAfter(seconds * 1000L + 500)
                .setContentIntent(open(app))
                .setCategory(NotificationCompat.CATEGORY_STOPWATCH)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .build()
            NotificationManagerCompat.from(app).notify(ID, n)
        }
        pending?.let(handler::removeCallbacks)
        val done = Runnable {
            runCatching {
                val n = NotificationCompat.Builder(app, DONE)
                    .setSmallIcon(R.drawable.ic_stat_jarvis)
                    .setContentTitle(s.getString(R.string.ui_wo_rest_over))
                    .setAutoCancel(true)
                    .setTimeoutAfter(60_000)
                    .setContentIntent(open(app))
                    .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                    .build()
                NotificationManagerCompat.from(app).notify(ID, n)
            }
        }
        pending = done
        handler.postDelayed(done, (endMs - System.currentTimeMillis()).coerceAtLeast(0))
    }

    fun cancel(ctx: Context) {
        pending?.let(handler::removeCallbacks)
        pending = null
        NotificationManagerCompat.from(ctx.applicationContext).cancel(ID)
    }
}

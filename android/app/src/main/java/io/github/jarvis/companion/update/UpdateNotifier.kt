package io.github.jarvis.companion.update

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R
import io.github.jarvis.companion.notify.Notifier

/** One quiet notification per version on its own low-importance channel (opt-in). */
object UpdateNotifier {
    const val CHANNEL = "updates"

    fun post(ctx: Context, info: UpdateInfo) {
        if (!Notifier.canPost(ctx)) return
        val nm = ctx.getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, "Updates", NotificationManager.IMPORTANCE_LOW).apply { description = "A newer Jarvis app is ready" },
            )
        }
        val open = PendingIntent.getActivity(
            ctx, 7001, Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        nm.notify(
            7001,
            NotificationCompat.Builder(ctx, CHANNEL).setSmallIcon(R.drawable.ic_stat_jarvis)
                .setContentTitle(io.github.jarvis.companion.ui.AppLocale.wrap(ctx).getString(io.github.jarvis.companion.R.string.nf_update_ready)).setContentText(io.github.jarvis.companion.ui.AppLocale.wrap(ctx).getString(io.github.jarvis.companion.R.string.nf_update_version, info.version))
                .setContentIntent(open).setAutoCancel(true).setOnlyAlertOnce(true).build(),
        )
    }
}

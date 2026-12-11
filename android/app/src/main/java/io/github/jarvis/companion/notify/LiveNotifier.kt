package io.github.jarvis.companion.notify

import android.app.AlarmManager
import android.app.Notification
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.LiveLeave
import io.github.jarvis.companion.data.LiveRules
import io.github.jarvis.companion.data.LiveStore

/**
 * The live leave-by (N41): one ongoing notification from about 30 minutes before departure, updated in place,
 * with a progress bar, a countdown and Route / Navigate / Skip. Android 16 shows it as a promoted ongoing
 * notification (ProgressStyle, status-bar chip); older versions get a plain ongoing notification with a bar.
 * Sound only for the first post and for a change of more than [LiveRules.SOUND_MIN] minutes.
 */
object LiveNotifier {
    private const val ID = 7_100_001
    private const val TICK_EVERY_MS = 2 * 60_000L

    /** A server update (`notice.live`): store it, then show, update or remove the notification. */
    @Synchronized
    fun onUpdate(ctx: Context, l: LiveLeave) {
        val prev = LiveStore.update(ctx, l)
        val shown = LiveStore.current(ctx)
        if (shown == null || shown.id != l.id) {
            cancel(ctx)
            return
        }
        show(ctx, shown, sound = LiveRules.soundOn(prev?.takeIf { it.active }, shown))
    }

    /** Re-post from the store without a sound (progress tick, boot); removes it once departure has passed. */
    @Synchronized
    fun refresh(ctx: Context) {
        val l = LiveStore.current(ctx)
        if (l == null) cancel(ctx) else show(ctx, l, sound = false)
    }

    fun skip(ctx: Context, id: String) {
        LiveStore.skip(ctx, id)
        cancel(ctx)
    }

    fun cancel(ctx: Context) {
        NotificationManagerCompat.from(ctx).cancel(ID)
        alarm(ctx, null)
    }

    private fun show(ctx: Context, l: LiveLeave, sound: Boolean) {
        if (!Notifier.canPost(ctx)) return
        Notifier.ensureChannels(ctx)
        val now = System.currentTimeMillis()
        val title = LiveRules.headline(l, ctx.getString(R.string.live_leave), ctx.getString(R.string.live_from))
        val status = when (LiveRules.onTime(l)) {
            true -> ctx.getString(R.string.live_on_time)
            false -> ctx.getString(R.string.live_delay, l.delayMin ?: 0)
            null -> ""
        }
        val arrive = l.arriveAt?.let { ctx.getString(R.string.live_arrive, LiveRules.clock(it)) }.orEmpty()
        val text = listOf(status, arrive).filter { it.isNotEmpty() }.joinToString(" · ")
        val pct = LiveRules.progress(l, now)
        val open = PendingIntent.getActivity(
            ctx, ID,
            Intent(ctx, MainActivity::class.java).putExtra(Notifier.EXTRA_OPEN, "route")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val b = NotificationCompat.Builder(ctx, NotifyRules.NOW)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(title)
            .setContentText(text)
            .setSubText(l.title.takeIf { it.isNotBlank() })
            .setContentIntent(open)
            .setOngoing(true)
            .setOnlyAlertOnce(!sound)
            .setSilent(!sound)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setWhen(l.departAt)
            .setShowWhen(true)
            .setUsesChronometer(true)
            .setChronometerCountDown(true)
            .setProgress(100, pct, false)
            .addAction(0, ctx.getString(R.string.live_route), open)
        LiveRules.navigateUri(l)?.let { uri ->
            val nav = Intent(Intent.ACTION_VIEW, Uri.parse(uri)).setPackage("com.google.android.apps.maps")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            val pi = PendingIntent.getActivity(ctx, ID + 1, nav, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            b.addAction(0, ctx.getString(R.string.live_navigate), pi)
        }
        b.addAction(
            0, ctx.getString(R.string.live_skip),
            PendingIntent.getBroadcast(
                ctx, ID + 2,
                Intent(ctx, NotifyReceiver::class.java).setAction(NotifyReceiver.ACTION_LIVE_SKIP).putExtra(EXTRA_LIVE_ID, l.id),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            ),
        )
        var n = b.build()
        if (Build.VERSION.SDK_INT >= 36) n = promoted(ctx, n, l, pct)
        try {
            NotificationManagerCompat.from(ctx).notify(ID, n)
            alarm(ctx, now + TICK_EVERY_MS)
        } catch (_: SecurityException) {
        }
    }

    /** Android 16: ProgressStyle with the progress bar, promoted to the status-bar chip ("8:12"). */
    private fun promoted(ctx: Context, n: Notification, l: LiveLeave, pct: Int): Notification = runCatching {
        Notification.Builder.recoverBuilder(ctx, n)
            .setStyle(
                Notification.ProgressStyle()
                    .setStyledByProgress(false)
                    .setProgressSegments(listOf(Notification.ProgressStyle.Segment(100)))
                    .setProgress(pct),
            )
            .setRequestPromotedOngoing(true)
            .setShortCriticalText(LiveRules.clock(l.departAt))
            .build()
    }.getOrDefault(n)

    /** A quiet refresh alarm so the bar moves and the notification disappears at departure, even with the app closed. */
    private fun alarm(ctx: Context, at: Long?) {
        val am = ctx.getSystemService(AlarmManager::class.java) ?: return
        val pi = PendingIntent.getBroadcast(
            ctx, ID + 3, Intent(ctx, NotifyReceiver::class.java).setAction(NotifyReceiver.ACTION_LIVE_TICK),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        if (at == null) am.cancel(pi) else am.setAndAllowWhileIdle(AlarmManager.RTC, at, pi)
    }

    const val EXTRA_LIVE_ID = "live_id"
}

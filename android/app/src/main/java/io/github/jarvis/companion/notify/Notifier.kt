package io.github.jarvis.companion.notify

import io.github.jarvis.companion.R

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.data.Jobs
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.Message

/** Android notifications for Jarvis messages: channels Messages / Alerts / Jobs, reply + button actions. */
object Notifier {
    const val EXTRA_MESSAGE_ID = "io.github.jarvis.companion.MESSAGE_ID"
    const val CONNECTION_CHANNEL = "connection"
    private const val GROUP = "jarvis-messages"
    private val shown = LinkedHashSet<String>()

    fun ensureChannels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        fun make(id: String, name: String, importance: Int, desc: String) {
            if (nm.getNotificationChannel(id) == null) {
                nm.createNotificationChannel(NotificationChannel(id, name, importance).apply { description = desc })
            }
        }
        make(NotifyRules.MESSAGES, "Messages", NotificationManager.IMPORTANCE_DEFAULT, "Replies and messages from Jarvis")
        make(NotifyRules.ALERTS, "Alerts", NotificationManager.IMPORTANCE_HIGH, "Errors, warnings and leave-by reminders")
        make(NotifyRules.JOBS, "Jobs", NotificationManager.IMPORTANCE_DEFAULT, "Background tasks and their results")
        make(CONNECTION_CHANNEL, "Background connection", NotificationManager.IMPORTANCE_MIN, "Shown while the app stays connected to Jarvis")
    }

    fun canPost(ctx: Context): Boolean =
        (Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) &&
            NotificationManagerCompat.from(ctx).areNotificationsEnabled()

    /** Called for message.created / message.edited events from the background stream. */
    @Synchronized
    fun onMessage(ctx: Context, type: String, m: Message) {
        val isShown = m.id in shown
        if (!NotifyRules.shouldPost(type, m, isShown, System.currentTimeMillis() / 1000.0)) return
        if (AppVisibility.chatVisible || !canPost(ctx)) return
        post(ctx, m, silent = isShown)
        shown += m.id
        while (shown.size > 50) shown.remove(shown.first())
    }

    fun openIntent(ctx: Context, messageId: String): PendingIntent = PendingIntent.getActivity(
        ctx, NotifyRules.notificationId(messageId),
        Intent(ctx, MainActivity::class.java).putExtra(EXTRA_MESSAGE_ID, messageId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun receiver(ctx: Context, action: String, m: Message, extra: Intent.() -> Unit, code: Int, mutable: Boolean) =
        PendingIntent.getBroadcast(
            ctx, code,
            Intent(ctx, NotifyReceiver::class.java).setAction(action).putExtra(EXTRA_MESSAGE_ID, m.id).apply(extra),
            (if (mutable) PendingIntent.FLAG_MUTABLE else PendingIntent.FLAG_IMMUTABLE) or PendingIntent.FLAG_UPDATE_CURRENT,
        )

    private fun post(ctx: Context, m: Message, silent: Boolean) {
        ensureChannels(ctx)
        val id = NotifyRules.notificationId(m.id)
        val body = NotifyRules.bodyText(m)
        val b = NotificationCompat.Builder(ctx, NotifyRules.channelFor(m.importance))
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(m.card?.title?.ifBlank { null } ?: "Jarvis")
            .setContentText(body.lineSequence().firstOrNull().orEmpty())
            .setStyle(NotificationCompat.BigTextStyle().bigText(body.take(4000)))
            .setContentIntent(openIntent(ctx, m.id))
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setSilent(silent)
            .setGroup(GROUP)
            .setCategory(if (m.importance == "alert") NotificationCompat.CATEGORY_REMINDER else NotificationCompat.CATEGORY_MESSAGE)
            .setPriority(if (m.importance == "alert") NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
            .setWhen((m.created * 1000).toLong())
        NotifyRules.actionButtons(m).forEachIndexed { i, btn ->
            val pi = receiver(ctx, NotifyReceiver.ACTION_BUTTON, m, { putExtra(NotifyReceiver.EXTRA_ACTION_ID, btn.actionId) }, id * 4 + i + 1, false)
            b.addAction(0, btn.label.take(30), pi)
        }
        val input = RemoteInput.Builder(NotifyReceiver.KEY_REPLY).setLabel("Reply to Jarvis").build()
        val replyPi = receiver(ctx, NotifyReceiver.ACTION_REPLY, m, {}, id * 4, true)
        b.addAction(
            NotificationCompat.Action.Builder(0, "Reply", replyPi)
                .addRemoteInput(input).setAllowGeneratedReplies(false)
                .setSemanticAction(NotificationCompat.Action.SEMANTIC_ACTION_REPLY).build(),
        )
        try {
            NotificationManagerCompat.from(ctx).notify(id, b.build())
        } catch (_: SecurityException) { // permission revoked meanwhile
        }
    }

    /** Replace a message's notification with a short, self-dismissing status line. */
    fun done(ctx: Context, messageId: String, text: String) {
        ensureChannels(ctx)
        val n = NotificationCompat.Builder(ctx, NotifyRules.MESSAGES)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle("Jarvis")
            .setContentText(text)
            .setContentIntent(openIntent(ctx, messageId))
            .setSilent(true)
            .setAutoCancel(true)
            .setTimeoutAfter(8_000)
            .build()
        try {
            NotificationManagerCompat.from(ctx).notify(NotifyRules.notificationId(messageId), n)
        } catch (_: SecurityException) {
        }
    }

    private val ongoing = LinkedHashSet<String>()

    private fun jobNotificationId(id: String) = 2_000_000 + (id.hashCode() and 0xFFFFF)

    /**
     * Background only: a silent ongoing notification ("jobhunt · searching · 2:10") while a sub-agent runs
     * longer than [Jobs.ONGOING_AFTER_S]; removed when it finishes or the app comes to the front.
     */
    @Synchronized
    fun onJob(ctx: Context, job: LiveJob) {
        val nm = NotificationManagerCompat.from(ctx)
        val now = android.os.SystemClock.elapsedRealtime()
        if (!job.active || AppVisibility.appVisible || !Jobs.wantsOngoing(job, now) || !canPost(ctx)) {
            if (ongoing.remove(job.id)) nm.cancel(jobNotificationId(job.id))
            return
        }
        ensureChannels(ctx)
        val open = PendingIntent.getActivity(
            ctx, jobNotificationId(job.id),
            Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = NotificationCompat.Builder(ctx, NotifyRules.JOBS)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(Jobs.ongoingText(job, now))
            .setContentText(if (job.needsYou) "needs you" else job.activity.ifBlank { job.title })
            .setContentIntent(open)
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setUsesChronometer(true)
            .setWhen(System.currentTimeMillis() - job.elapsed * 1000)
            .build()
        try {
            nm.notify(jobNotificationId(job.id), n)
            ongoing += job.id
        } catch (_: SecurityException) {
        }
    }

    /** The app came to the front: the agents strip shows the jobs, drop their notifications. */
    @Synchronized
    fun clearJobs(ctx: Context) {
        val nm = NotificationManagerCompat.from(ctx)
        ongoing.forEach { nm.cancel(jobNotificationId(it)) }
        ongoing.clear()
    }

    /** The chat is on screen: clear message notifications. */
    @Synchronized
    fun clearMessages(ctx: Context) {
        val nm = NotificationManagerCompat.from(ctx)
        shown.forEach { nm.cancel(NotifyRules.notificationId(it)) }
        shown.clear()
    }
}

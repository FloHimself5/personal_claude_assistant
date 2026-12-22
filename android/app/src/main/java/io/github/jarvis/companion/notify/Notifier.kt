package io.github.jarvis.companion.notify

import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.appStrings

import android.Manifest
import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import android.text.SpannableString
import android.text.style.ForegroundColorSpan
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import androidx.core.app.RemoteInput
import androidx.core.content.ContextCompat
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.data.Jobs
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.Notice
import io.github.jarvis.companion.notify.NotifyRules.BtnKind
import io.github.jarvis.companion.notify.NotifyRules.Layout

/**
 * Android notifications for Jarvis messages. Channels by tier (Jetzt handeln / Für dich / Irgendwann), the title and
 * body come from the notice, buttons by layout, sub-agent questions as conversations, one ongoing notification per
 * running task, grouping per channel, lock-screen privacy.
 */
object Notifier {
    const val EXTRA_MESSAGE_ID = "io.github.jarvis.companion.MESSAGE_ID"
    const val EXTRA_OPEN = "io.github.jarvis.companion.OPEN"

    /** The Inbox item a `needs_you` notice is about; a tap opens it in the Inbox tab. */
    const val EXTRA_INBOX_ID = "io.github.jarvis.companion.INBOX_ID"
    const val CONNECTION_CHANNEL = ConnectionNotificationLogic.LOUD_CHANNEL
    private const val GROUP_PREFIX = "jarvis-"
    private val shown = LinkedHashSet<String>()
    private val titles = HashMap<String, LinkedHashMap<String, String>>() // channel -> message id -> title
    private var progressSeen = false

    val CHANNEL_NAMES = linkedMapOf(
        NotifyRules.NOW to "Jetzt handeln",
        NotifyRules.FOR_YOU to "Für dich",
        NotifyRules.WHENEVER to "Irgendwann",
    )

    fun ensureChannels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        try {
            NotifyRules.OLD_CHANNELS.forEach { id -> if (nm.getNotificationChannel(id) != null) nm.deleteNotificationChannel(id) }
            // the progress channel is silent: an earlier build created it with default importance
            nm.getNotificationChannel(NotifyRules.JOBS)?.let { if (it.importance > NotificationManager.IMPORTANCE_LOW) nm.deleteNotificationChannel(NotifyRules.JOBS) }
        } catch (_: Exception) { // never crash an upgrade over a channel clean-up
        }
        fun make(id: String, name: String, importance: Int, desc: String, quiet: Boolean = false) {
            if (nm.getNotificationChannel(id) == null) {
                nm.createNotificationChannel(
                    NotificationChannel(id, name, importance).apply {
                        description = desc
                        if (quiet) { setSound(null, null); enableVibration(false) }
                    },
                )
            }
        }
        make(NotifyRules.NOW, "Jetzt handeln", NotificationManager.IMPORTANCE_HIGH, "Freigaben, Fragen, Erinnerungen und Warnungen: sofort sichtbar mit Ton")
        make(NotifyRules.FOR_YOU, "Für dich", NotificationManager.IMPORTANCE_DEFAULT, "Antworten, Nachrichten, das Briefing und Ergebnisse")
        make(NotifyRules.WHENEVER, "Irgendwann", NotificationManager.IMPORTANCE_LOW, "Lernen, Berichte und Kleinigkeiten: still", quiet = true)
        make(NotifyRules.JOBS, "Aufgaben (Fortschritt)", NotificationManager.IMPORTANCE_LOW, "Laufende Aufgaben, still", quiet = true)
        make(CONNECTION_CHANNEL, "Background connection", NotificationManager.IMPORTANCE_MIN, "Shown while the app stays connected to Jarvis")
        if (nm.getNotificationChannel(ConnectionNotificationLogic.QUIET_CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(ConnectionNotificationLogic.QUIET_CHANNEL, "Background connection (quiet)", NotificationManager.IMPORTANCE_MIN).apply {
                    description = "Required by Android while the app stays connected to Jarvis; no icon, no badge, hidden on the lock screen"
                    setShowBadge(false)
                    lockscreenVisibility = android.app.Notification.VISIBILITY_SECRET
                    setSound(null, null); enableVibration(false)
                },
            )
        }
    }

    /** "Car connected": a notification that opens the Drive screen (big buttons). */
    @android.annotation.SuppressLint("MissingPermission")
    fun offerDrive(ctx: Context) {
        if (!canPost(ctx)) return
        ensureChannels(ctx)
        val open = PendingIntent.getActivity(
            ctx, 7410,
            Intent(ctx, MainActivity::class.java).setAction(MainActivity.ACTION_DRIVE).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = NotificationCompat.Builder(ctx, NotifyRules.FOR_YOU)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(ctx.getString(R.string.drive_offer_title))
            .setContentText(ctx.getString(R.string.drive_offer_text))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setTimeoutAfter(10 * 60 * 1000L)
            .build()
        NotificationManagerCompat.from(ctx).notify(7410, n)
    }

    fun canPost(ctx: Context): Boolean =
        (Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) &&
            NotificationManagerCompat.from(ctx).areNotificationsEnabled()

    /** Called for message.created / message.edited events from the background stream. */
    @Synchronized
    fun onMessage(ctx: Context, type: String, m: Message) {
        m.notice.live?.let { // a live leave-by: one ongoing notification, updated in place (never a message notification)
            LiveNotifier.onUpdate(ctx, it)
            return
        }
        if (NotifyRules.isProgress(m)) {
            onProgress(ctx, m)
            return
        }
        val isShown = m.id in shown
        if (!NotifyRules.shouldPost(type, m, isShown, System.currentTimeMillis() / 1000.0)) return
        if (AppVisibility.chatVisible || !canPost(ctx)) return
        val live = AppVisibility.overlayVisible && io.github.jarvis.companion.widget.AskService.active
        if (io.github.jarvis.companion.widget.TalkLogic.coveredByOverlay(live, AppVisibility.wasSeen(m.id), m.notice.kind)) return
        post(ctx, m, silent = isShown)
        shown += m.id
        while (shown.size > 50) shown.remove(shown.first())
    }

    /** One silent ongoing notification per task (N62), removed when the task is done. */
    private fun onProgress(ctx: Context, m: Message) {
        val job = m.notice.job ?: return
        progressSeen = true
        val nm = NotificationManagerCompat.from(ctx)
        val id = NotifyRules.notificationIdForJob(job.id)
        if (job.done || AppVisibility.appVisible || !canPost(ctx)) {
            if (ongoing.remove(job.id) || job.done) nm.cancel(id)
            return
        }
        ensureChannels(ctx)
        val n = NotificationCompat.Builder(ctx, NotifyRules.JOBS)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(NotifyRules.progressText(job))
            .setContentIntent(openIntent(ctx, m))
            .setProgress(0, 0, true)
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .build()
        try {
            nm.notify(id, n)
            ongoing += job.id
        } catch (_: SecurityException) {
        }
    }

    fun openIntent(ctx: Context, m: Message): PendingIntent = PendingIntent.getActivity(
        ctx, NotifyRules.notificationId(m.id),
        Intent(ctx, MainActivity::class.java).putExtra(EXTRA_MESSAGE_ID, m.id).putExtra(EXTRA_OPEN, m.notice.open).putExtra(EXTRA_INBOX_ID, m.notice.inboxId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun receiver(ctx: Context, action: String, m: Message, extra: Intent.() -> Unit, code: Int, mutable: Boolean) =
        PendingIntent.getBroadcast(
            ctx, code,
            Intent(ctx, NotifyReceiver::class.java).setAction(action).putExtra(EXTRA_MESSAGE_ID, m.id)
                .putExtra(NotifyReceiver.EXTRA_TITLE, NotifyRules.titleOf(m)).putExtra(NotifyReceiver.EXTRA_BODY, NotifyRules.bodyOf(m))
                .putExtra(NotifyReceiver.EXTRA_KIND, m.notice.kind).putExtra(NotifyReceiver.EXTRA_TIER, m.notice.tier)
                .putExtra(EXTRA_OPEN, m.notice.open).apply(extra),
            (if (mutable) PendingIntent.FLAG_MUTABLE else PendingIntent.FLAG_IMMUTABLE) or PendingIntent.FLAG_UPDATE_CURRENT,
        )

    private fun agentPerson(name: String) = Person.Builder().setName(name).setKey("agent:$name").setBot(true).build()

    /** A long-lived conversation shortcut per agent so the system treats it as a conversation. */
    private fun pushShortcut(ctx: Context, p: Person) {
        runCatching {
            ShortcutManagerCompat.pushDynamicShortcut(
                ctx,
                ShortcutInfoCompat.Builder(ctx, "agent:" + p.name)
                    .setShortLabel(p.name ?: "Agent").setLongLived(true).setPerson(p)
                    .setIntent(Intent(ctx, MainActivity::class.java).setAction(Intent.ACTION_VIEW))
                    .build(),
            )
        }
    }

    private fun style(ctx: Context, m: Message, layout: Layout, body: String): NotificationCompat.Style =
        when {
            NotifyRules.isAgentConversation(m) -> {
                val agent = agentPerson(NotifyRules.agentName(m.notice.title))
                pushShortcut(ctx, agent)
                NotificationCompat.MessagingStyle(Person.Builder().setName("Du").build())
                    .addMessage(body.take(4000), (m.created * 1000).toLong(), agent)
            }
            layout == Layout.BRIEFING -> NotificationCompat.BigTextStyle().bigText(NotifyRules.briefingLines(m))
            else -> NotificationCompat.BigTextStyle().bigText(body.take(4000)).setBigContentTitle(NotifyRules.titleOf(m))
        }

    private fun post(ctx: Context, m: Message, silent: Boolean) {
        ensureChannels(ctx)
        val id = NotifyRules.notificationId(m.id)
        val channel = NotifyRules.channelFor(m)
        val layout = NotifyRules.layoutOf(m)
        val title = NotifyRules.titleOf(m)
        val body = NotifyRules.bodyOf(m)
        val actNow = channel == NotifyRules.NOW
        val b = NotificationCompat.Builder(ctx, channel)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(title)
            .setContentText(if (layout == Layout.BRIEFING) NotifyRules.briefingLines(m).lineSequence().firstOrNull().orEmpty() else body.lineSequence().firstOrNull().orEmpty())
            .setStyle(style(ctx, m, layout, body))
            .setContentIntent(openIntent(ctx, m))
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setSilent(silent)
            .setGroup(GROUP_PREFIX + channel)
            .setCategory(
                when {
                    layout == Layout.REMINDER -> NotificationCompat.CATEGORY_REMINDER
                    m.notice.kind == "safety" -> NotificationCompat.CATEGORY_ALARM
                    else -> NotificationCompat.CATEGORY_MESSAGE
                },
            )
            .setPriority(if (actNow) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
            .setWhen((m.created * 1000).toLong())
            .setVisibility(if (NotifyRules.isPublic(m)) NotificationCompat.VISIBILITY_PUBLIC else NotificationCompat.VISIBILITY_PRIVATE)
        if (NotifyRules.isAgentConversation(m)) b.setShortcutId("agent:" + NotifyRules.agentName(m.notice.title))
        if (!NotifyRules.isPublic(m)) {
            b.setPublicVersion(
                NotificationCompat.Builder(ctx, channel).setSmallIcon(R.drawable.ic_stat_jarvis)
                    .setContentTitle(io.github.jarvis.companion.ui.AppLocale.wrap(ctx).getString(io.github.jarvis.companion.R.string.nf_new_message)).setContentText(io.github.jarvis.companion.ui.AppLocale.wrap(ctx).getString(io.github.jarvis.companion.R.string.nf_new_message_sub)).build(),
            )
        }
        NotifyRules.buttonsFor(m).forEachIndexed { i, btn -> addButton(ctx, b, m, layout, btn, id * 8 + i) }
        try {
            NotificationManagerCompat.from(ctx).notify(id, b.build())
            track(ctx, channel, m.id, title)
        } catch (_: SecurityException) { // permission revoked meanwhile
        }
    }

    private fun addButton(ctx: Context, b: NotificationCompat.Builder, m: Message, layout: Layout, btn: NotifyRules.Btn, code: Int) {
        when (btn.kind) {
            BtnKind.REPLY -> {
                val quiz = layout == Layout.QUIZ
                val input = RemoteInput.Builder(NotifyReceiver.KEY_REPLY).setLabel(if (quiz) "Antwort eingeben" else "Antwort an " + NotifyRules.agentName(m.notice.title)).build()
                val pi = receiver(ctx, if (quiz) NotifyReceiver.ACTION_QUIZ_REPLY else NotifyReceiver.ACTION_JOB_REPLY, m, {
                    if (quiz) putExtra(NotifyReceiver.EXTRA_OPTS, NotifyRules.answerOptions(m).toTypedArray())
                }, code, true)
                b.addAction(
                    NotificationCompat.Action.Builder(0, btn.label, pi).addRemoteInput(input).setAllowGeneratedReplies(false).build(),
                )
            }
            BtnKind.LISTEN, BtnKind.OPEN -> b.addAction(0, btn.label, openIntent(ctx, m))
            else -> {
                val pi = receiver(ctx, NotifyReceiver.ACTION_BUTTON, m, {
                    putExtra(NotifyReceiver.EXTRA_ACTION_ID, btn.actionId); putExtra(NotifyReceiver.EXTRA_BTN, btn.kind.name)
                }, code, false)
                b.addAction(0, label(btn), pi)
            }
        }
    }

    /** Deny is shown as a negative action: red text. */
    private fun label(btn: NotifyRules.Btn): CharSequence {
        val t = btn.label.take(30)
        if (btn.kind != BtnKind.DENY) return t
        return SpannableString(t).apply { setSpan(ForegroundColorSpan(Color.parseColor("#D93025")), 0, length, 0) }
    }

    /** Track titles per channel; from two items on, show an InboxStyle summary ("3 Berichte"). */
    private fun track(ctx: Context, channel: String, id: String, title: String) {
        val map = titles.getOrPut(channel) { LinkedHashMap() }
        map.remove(id)
        map[id] = title
        while (map.size > 20) map.remove(map.keys.first())
        if (map.size < 2) return
        val inbox = NotificationCompat.InboxStyle().setBigContentTitle(NotifyRules.summaryTitle(channel, map.size))
        map.values.toList().takeLast(5).forEach { inbox.addLine(it) }
        val n = NotificationCompat.Builder(ctx, channel)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(NotifyRules.summaryTitle(channel, map.size))
            .setStyle(inbox)
            .setGroup(GROUP_PREFIX + channel).setGroupSummary(true)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
            .setAutoCancel(true).setOnlyAlertOnce(true).setSilent(true)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setContentIntent(PendingIntent.getActivity(ctx, summaryId(channel), Intent(ctx, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE))
            .build()
        runCatching { NotificationManagerCompat.from(ctx).notify(summaryId(channel), n) }
    }

    private fun summaryId(channel: String) = 900_000 + NotifyRules.TIER_CHANNELS.indexOf(channel).coerceAtLeast(0)

    /** Re-post a reminder after the snooze time. */
    fun snooze(ctx: Context, m: Message, minutes: Int = NotifyRules.SNOOZE_MINUTES) {
        val am = ctx.getSystemService(AlarmManager::class.java)
        val pi = receiver(ctx, NotifyReceiver.ACTION_SNOOZE_FIRE, m, {}, NotifyRules.notificationId(m.id) * 8 + 7, false)
        am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, System.currentTimeMillis() + minutes * 60_000L, pi)
    }

    /** The reminder comes back (from the snooze alarm). */
    fun repost(ctx: Context, m: Message) {
        if (canPost(ctx)) post(ctx, m, silent = false)
    }

    /** "Test senden" in Settings: one sample notification in a channel. */
    fun test(ctx: Context, channel: String) {
        val (kind, title, body, open) = when (channel) {
            NotifyRules.NOW -> listOf("time_critical", "Test: Jetzt handeln", "So sieht eine dringende Erinnerung aus.", "chat")
            NotifyRules.FOR_YOU -> listOf("conversation", "Test: Für dich", "So sieht eine normale Nachricht aus.", "chat")
            else -> listOf("report", "Test: Irgendwann", "So sieht eine stille Meldung aus.", "chat")
        }
        val tier = channel
        val m = Message("test-$channel", "assistant", body, System.currentTimeMillis() / 1000.0, notice = Notice(kind, tier, open, title, body))
        post(ctx, m, silent = false)
    }

    /** Replace a message's notification with a short, self-dismissing status line. */
    fun done(ctx: Context, messageId: String, text: String) {
        ensureChannels(ctx)
        val n = NotificationCompat.Builder(ctx, NotifyRules.FOR_YOU)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(text)
            .setContentIntent(openIntent(ctx, Message(messageId, "assistant", "", 0.0)))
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

    private fun jobNotificationId(id: String) = NotifyRules.notificationIdForJob(id)

    /**
     * Background only: a silent ongoing notification ("jobhunt · searching · 2:10") while a sub-agent runs
     * longer than [Jobs.ONGOING_AFTER_S]; removed when it finishes or the app comes to the front.
     */
    @Synchronized
    fun onJob(ctx: Context, job: LiveJob) {
        val nm = NotificationManagerCompat.from(ctx)
        val now = android.os.SystemClock.elapsedRealtime()
        if (progressSeen) return // the server sends progress messages itself (one notification per task)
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
            .setContentTitle(Jobs.ongoingText(job, now, ctx.appStrings()))
            .setContentText(if (job.needsYou) io.github.jarvis.companion.ui.AppLocale.wrap(ctx).getString(io.github.jarvis.companion.R.string.badge_needs_you) else job.activity.ifBlank { job.title })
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
        titles.clear()
        NotifyRules.TIER_CHANNELS.forEach { nm.cancel(summaryId(it)) }
    }
}

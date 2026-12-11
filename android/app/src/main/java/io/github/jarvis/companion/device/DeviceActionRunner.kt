package io.github.jarvis.companion.device

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.notify.AppVisibility
import io.github.jarvis.companion.notify.Notifier
import io.github.jarvis.companion.notify.NotifyRules

/**
 * Runs the device actions of `action` cards. Android only lets a visible app start the clock app, so: app on
 * screen → run now; the assistant overlay showing → it runs them ([takePending]); otherwise a notification whose
 * tap runs them. Every message runs once (remembered), and only while it is fresh.
 */
object DeviceActionRunner {
    private const val PREFS = "device_actions"
    private const val KEY_DONE = "done"
    private val handled = LinkedHashSet<String>() // this process: notified or queued, not yet run
    private val pending = ArrayList<Pair<String, List<DeviceAction>>>()

    @Volatile var overlayShowing = false

    /** A live message arrived (chat stream, background stream or the ask service). */
    @Synchronized
    fun onMessage(ctx: Context, m: Message) {
        val req = request(m) ?: return
        if (!req.auto || m.isUser || !DeviceActions.fresh(m.created, System.currentTimeMillis())) return
        if (isDone(ctx, m.id) || m.id in handled) return
        handled += m.id
        while (handled.size > 50) handled.remove(handled.first())
        when {
            AppVisibility.appVisible -> run(ctx, m.id, req.actions)
            overlayShowing -> pending += m.id to req.actions
            else -> notify(ctx, m, req.actions)
        }
    }

    fun request(m: Message): ActionRequest? = m.card?.takeIf { it.kind == "action" }?.request

    /** Starts every action (once per [messageId]); true when the clock app was asked. Never throws. */
    @Synchronized
    fun run(ctx: Context, messageId: String, actions: List<DeviceAction>, launch: (Intent) -> Unit = { ctx.startActivity(it) }): Boolean {
        markDone(ctx, messageId)
        var ok = false
        for (a in actions) {
            try {
                launch(intent(ctx, a).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                ok = true
            } catch (_: Exception) { // no clock app, or SET_ALARM missing
            }
        }
        NotificationManagerCompat.from(ctx).cancel(NotifyRules.notificationId("device:$messageId"))
        return ok
    }

    /** Actions the overlay should run now (it starts them itself with the assistant privileges). */
    @Synchronized
    fun takePending(): List<Pair<String, List<DeviceAction>>> = pending.toList().also { pending.clear() }

    fun intent(ctx: Context, a: DeviceAction): Intent {
        val (action, extras) = DeviceActions.intentSpec(a)
        if (a is DeviceAction.OpenApp) {
            return if (a.uri != null) Intent(action, Uri.parse(a.uri)).setPackage(a.packageName)
            else ctx.packageManager.getLaunchIntentForPackage(a.packageName) ?: throw IllegalStateException("${a.app} not installed")
        }
        return Intent(action).apply {
            extras.forEach { (k, v) ->
                when (v) {
                    is Int -> putExtra(k, v)
                    is Boolean -> putExtra(k, v)
                    is String -> putExtra(k, v)
                    is ArrayList<*> -> putIntegerArrayListExtra(k, ArrayList(v.filterIsInstance<Int>()))
                }
            }
        }
    }

    fun isDone(ctx: Context, id: String) = id in done(ctx)

    private fun done(ctx: Context): List<String> =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_DONE, "").orEmpty().split(',').filter { it.isNotEmpty() }

    private fun markDone(ctx: Context, id: String) {
        val all = (done(ctx) + id).distinct().takeLast(50)
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY_DONE, all.joinToString(",")).apply()
    }

    private fun notify(ctx: Context, m: Message, actions: List<DeviceAction>) {
        if (!Notifier.canPost(ctx)) return
        Notifier.ensureChannels(ctx)
        val first = actions.first()
        val id = NotifyRules.notificationId("device:${m.id}")
        val run = PendingIntent.getActivity(
            ctx, id, intent(ctx, first).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = NotificationCompat.Builder(ctx, NotifyRules.ALERTS)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(first.summary)
            .setContentText(if (first is DeviceAction.OpenApp) "Tap to open ${first.app.replaceFirstChar { it.uppercase() }}" else "Tap to set it on this phone")
            .setContentIntent(run)
            .setAutoCancel(true)
            .build()
        try {
            NotificationManagerCompat.from(ctx).notify(id, n)
        } catch (_: SecurityException) {
        }
    }
}

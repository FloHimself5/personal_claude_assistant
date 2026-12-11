package io.github.jarvis.companion.briefing

import android.app.AlarmManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.util.Log
import io.github.jarvis.companion.location.Uploader
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.util.concurrent.atomic.AtomicBoolean

/** The morning brief is delivered when the phone reports that you woke up. Only the reason ("woke at" now) leaves the phone. */
class WakeSettings private constructor(context: Context) {
    private val prefs = context.getSharedPreferences("wake", Context.MODE_PRIVATE)

    var enabled: Boolean
        get() = prefs.getBoolean("enabled", true)
        set(v) = prefs.edit().putBoolean("enabled", v).apply()

    /** Trigger time of the next alarm clock we saw last (0 = none). */
    var nextAlarmMs: Long
        get() = prefs.getLong("next_alarm", 0)
        set(v) = prefs.edit().putLong("next_alarm", v).apply()

    var lastPresentMs: Long
        get() = prefs.getLong("last_present", 0)
        set(v) = prefs.edit().putLong("last_present", v).apply()

    var doneDay: String
        get() = prefs.getString("done_day", "") ?: ""
        set(v) = prefs.edit().putString("done_day", v).apply()

    companion object {
        @Volatile private var instance: WakeSettings? = null
        fun get(context: Context): WakeSettings =
            instance ?: synchronized(this) { instance ?: WakeSettings(context.applicationContext).also { instance = it } }
    }
}

/** Pure decisions (unit-testable): which events count as waking up. */
object WakeRules {
    const val GAP_MS = 4 * 3_600_000L
    private val FROM = LocalTime.of(4, 0)
    private val TO = LocalTime.of(11, 0)

    fun inMorning(t: LocalTime) = !t.isBefore(FROM) && !t.isAfter(TO)

    /** The alarm that was set rang (its time is just behind us) and is gone or replaced. */
    fun alarmDismissed(prevMs: Long, nextMs: Long, nowMs: Long): Boolean =
        prevMs > 0 && prevMs <= nowMs + 120_000 && prevMs >= nowMs - 6 * 3_600_000L && nextMs != prevMs

    /** The first unlock after a long gap (the night), in the morning hours. */
    fun firstUnlock(lastPresentMs: Long, nowMs: Long, t: LocalTime): Boolean = inMorning(t) && nowMs - lastPresentMs >= GAP_MS

    /** A sleep session that ended in the last 90 minutes. */
    fun sleepEnded(endMs: Long, nowMs: Long): Boolean = endMs in (nowMs - 90 * 60_000L)..nowMs
}

object WakeDetector {
    private const val TAG = "JarvisWake"
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val started = AtomicBoolean(false)

    /** Registers the ACTION_USER_PRESENT receiver (cannot be declared in the manifest) once per process. */
    fun start(ctx: Context) {
        if (!started.compareAndSet(false, true)) return
        val app = ctx.applicationContext
        app.registerReceiver(
            object : BroadcastReceiver() {
                override fun onReceive(c: Context, i: Intent) = onUserPresent(c)
            },
            IntentFilter(Intent.ACTION_USER_PRESENT),
        )
        remember(app)
    }

    private fun remember(ctx: Context) {
        val s = WakeSettings.get(ctx)
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as? AlarmManager
        if (s.nextAlarmMs == 0L) s.nextAlarmMs = am?.nextAlarmClock?.triggerTime ?: 0
    }

    fun onNextAlarmChanged(ctx: Context) {
        val s = WakeSettings.get(ctx)
        val am = ctx.getSystemService(Context.ALARM_SERVICE) as? AlarmManager ?: return
        val next = am.nextAlarmClock?.triggerTime ?: 0
        val prev = s.nextAlarmMs
        s.nextAlarmMs = next
        if (WakeRules.alarmDismissed(prev, next, System.currentTimeMillis())) report(ctx, "alarm_dismissed")
    }

    fun onUserPresent(ctx: Context) {
        val s = WakeSettings.get(ctx)
        val now = System.currentTimeMillis()
        val first = WakeRules.firstUnlock(s.lastPresentMs, now, LocalTime.now())
        s.lastPresentMs = now
        if (first) report(ctx, "first_unlock")
    }

    /** From the Health Connect sync: the newest sleep session's end (epoch seconds), when available. */
    fun onSleepEnd(ctx: Context, endEpochSec: Long?) {
        if (endEpochSec != null && WakeRules.sleepEnded(endEpochSec * 1000, System.currentTimeMillis())) report(ctx, "sleep_end")
    }

    fun report(ctx: Context, reason: String) {
        val app = ctx.applicationContext
        val s = WakeSettings.get(app)
        val today = LocalDate.now(ZoneId.systemDefault()).toString()
        if (!s.enabled || s.doneDay == today) return
        val api = Uploader.api(app) ?: return
        scope.launch {
            try {
                val why = api.briefingWake(reason)
                // delivered, or someone was first: done for today; outside the server's window: try again later
                if (why == reason || why == "already_delivered" || why == "disabled") s.doneDay = today
                Log.i(TAG, "wake $reason -> $why")
            } catch (e: Exception) {
                Log.w(TAG, "wake event not sent: $e")
            }
        }
    }
}

/** ACTION_NEXT_ALARM_CLOCK_CHANGED: the alarm that just rang changed the next alarm. */
class NextAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == AlarmManager.ACTION_NEXT_ALARM_CLOCK_CHANGED) WakeDetector.onNextAlarmChanged(context)
    }
}

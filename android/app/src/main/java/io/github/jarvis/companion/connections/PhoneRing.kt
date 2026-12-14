package io.github.jarvis.companion.connections

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.TokenStore
import org.json.JSONObject

/** The decision for a `phone.ring` command; pure, unit tested. */
sealed class RingDecision {
    data class Ring(val seconds: Int) : RingDecision()
    data class Refuse(val error: String) : RingDecision()
}

object RingLogic {
    const val DEFAULT_SECONDS = 60
    const val MAX_SECONDS = 120
    const val MIN_SECONDS = 5
    const val PREF_ALLOW_OTHERS = "ring.allow_others"

    /**
     * Ring when the command is for this device (no `device` = every phone; otherwise the name must match,
     * case-insensitive) and comes from the owner ("self"); someone else's ring needs [allowOthers]
     * ("let others ring my phone", default off). The duration is clamped, so the alarm always ends.
     */
    fun decide(payload: JSONObject, myName: String?, allowOthers: Boolean): RingDecision {
        val target = payload.optString("device").trim()
        if (target.isNotEmpty() && !target.equals(myName?.trim().orEmpty(), ignoreCase = true)) {
            return RingDecision.Refuse("not this device")
        }
        if (payload.optString("by", "self") != "self" && !allowOthers) {
            return RingDecision.Refuse("ringing by others is off")
        }
        val s = payload.optInt("seconds", DEFAULT_SECONDS).coerceIn(MIN_SECONDS, MAX_SECONDS)
        return RingDecision.Ring(s)
    }

    /** Whether a `phone.ring_stop` is for this device. */
    fun stopApplies(payload: JSONObject, myName: String?): Boolean {
        val target = payload.optString("device").trim()
        return target.isEmpty() || target.equals(myName?.trim().orEmpty(), ignoreCase = true)
    }
}

/** Loud alarm on the alarm stream (rings on silent/DND where Android allows), vibration, full-screen notification. */
object PhoneRing {
    private const val CHANNEL = "find_phone"
    private const val NOTIF_ID = 7731
    const val ACTION_STOP = "io.github.jarvis.companion.RING_STOP"
    private val main = Handler(Looper.getMainLooper())
    private var player: MediaPlayer? = null
    private var savedVolume: Int? = null
    private val autoStop = Runnable { stop(appCtx ?: return@Runnable) }
    private var appCtx: Context? = null

    @Synchronized
    fun handleRing(ctx: Context, payload: JSONObject): JSONObject {
        val app = ctx.applicationContext
        val allow = app.getSharedPreferences("ring", Context.MODE_PRIVATE).getBoolean(RingLogic.PREF_ALLOW_OTHERS, false)
        val name = TokenStore(app).deviceName
        return when (val d = RingLogic.decide(payload, name, allow)) {
            is RingDecision.Refuse -> JSONObject().put("ok", false).put("error", d.error)
            is RingDecision.Ring -> try {
                start(app, d.seconds)
                JSONObject().put("ok", true).put("device", name ?: JSONObject.NULL)
            } catch (e: Exception) {
                stop(app)
                JSONObject().put("ok", false).put("error", e.message ?: "could not ring")
            }
        }
    }

    @Synchronized
    fun handleStop(ctx: Context, payload: JSONObject): JSONObject {
        val app = ctx.applicationContext
        if (!RingLogic.stopApplies(payload, TokenStore(app).deviceName)) return JSONObject().put("ok", false).put("error", "not this device")
        stop(app)
        return JSONObject().put("ok", true)
    }

    private fun start(app: Context, seconds: Int) {
        stop(app)
        appCtx = app
        val am = app.getSystemService(AudioManager::class.java)
        savedVolume = am.getStreamVolume(AudioManager.STREAM_ALARM)
        am.setStreamVolume(AudioManager.STREAM_ALARM, am.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0)
        val attrs = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build()
        val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM) ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
        player = MediaPlayer().apply {
            setAudioAttributes(attrs)
            setDataSource(app, uri)
            isLooping = true
            prepare()
            start()
        }
        app.getSystemService(Vibrator::class.java)?.vibrate(VibrationEffect.createWaveform(longArrayOf(0, 800, 400), 0), attrs)
        notify(app)
        main.postDelayed(autoStop, seconds * 1000L)
    }

    @Synchronized
    fun stop(app: Context) {
        main.removeCallbacks(autoStop)
        runCatching { player?.stop() }
        runCatching { player?.release() }
        player = null
        savedVolume?.let { v -> runCatching { app.getSystemService(AudioManager::class.java).setStreamVolume(AudioManager.STREAM_ALARM, v, 0) } }
        savedVolume = null
        runCatching { app.getSystemService(Vibrator::class.java)?.cancel() }
        runCatching { app.getSystemService(NotificationManager::class.java).cancel(NOTIF_ID) }
    }

    private fun notify(app: Context) {
        val nm = app.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, app.getString(R.string.ring_channel), NotificationManager.IMPORTANCE_HIGH).apply { setSound(null, null) },
        )
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val open = PendingIntent.getActivity(app, 0, Intent(app, MainActivity::class.java), flags)
        val stop = PendingIntent.getBroadcast(app, 1, Intent(app, RingStopReceiver::class.java).setAction(ACTION_STOP), flags)
        val n = Notification.Builder(app, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(app.getString(R.string.ring_title))
            .setContentText(app.getString(R.string.ring_text))
            .setCategory(Notification.CATEGORY_ALARM)
            .setOngoing(true)
            .setContentIntent(open)
            .setFullScreenIntent(open, true)
            .addAction(Notification.Action.Builder(null, app.getString(R.string.ring_stop), stop).build())
            .build()
        nm.notify(NOTIF_ID, n)
    }
}

/** The big "Stop" button of the ring notification. */
class RingStopReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        PhoneRing.stop(context.applicationContext)
    }
}

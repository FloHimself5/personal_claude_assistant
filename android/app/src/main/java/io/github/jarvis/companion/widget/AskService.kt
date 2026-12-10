package io.github.jarvis.companion.widget

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.share.Staging
import io.github.jarvis.companion.voice.SpeechPlayer
import io.github.jarvis.companion.voice.SpokenSettings
import io.github.jarvis.companion.voice.VoiceRecorder
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.Response
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID

/**
 * Voice round trip of the "Ask Jarvis" widget without opening the app: records a memo (foreground service, type
 * microphone, started from the widget's click PendingIntent which is exempt from the background-start rules),
 * uploads it like the chat's push-to-talk, collects transcript + answer from `/events`, plays the spoken reply and
 * writes every step into [AskStore] for the widget to draw.
 */
class AskService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var recorder: VoiceRecorder? = null
    private var session: Job? = null
    private var stopRequested = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action ?: ACTION_TOGGLE
        // every startForegroundService() must be answered with startForeground() within seconds
        val ok = goForeground(if (recorder?.recording == true) TEXT_LISTENING else TEXT_WORKING, microphone = session == null || recorder?.recording == true)
        if (!ok && session == null) {
            scope.launch { AskStore.update(this@AskService) { it.failed("Microphone not available, open Jarvis once to allow it", now()) } }
            stopSelf()
            return START_NOT_STICKY
        }
        when {
            action == ACTION_CANCEL -> cancelAll()
            session == null -> begin()
            action == ACTION_TOGGLE || action == ACTION_STOP -> stopRequested = true // send what was said so far
        }
        return START_NOT_STICKY
    }

    private fun begin() {
        stopRequested = false
        session = scope.launch {
            try {
                run()
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "ask failed: $e")
                AskStore.update(this@AskService) { it.failed(describe(e), now()) }
            } finally {
                recorder?.cancel()
                recorder = null
                SpeechPlayer.stop()
                session = null
                stopSelf()
            }
        }
    }

    private suspend fun run() {
        val ctx = applicationContext
        val api = Uploader.api(ctx) ?: return fail("Not paired, open Jarvis first")
        val rec = VoiceRecorder(ctx)
        try {
            rec.start()
        } catch (e: Exception) {
            return fail("Can't open the microphone")
        }
        recorder = rec
        val t0 = SystemClock.elapsedRealtime()
        AskStore.update(ctx) { it.startRecording(now()) }
        val detector = SilenceDetector(t0)
        var verdict = SilenceDetector.Verdict.CONTINUE
        while (!stopRequested && verdict == SilenceDetector.Verdict.CONTINUE) {
            delay(100)
            verdict = detector.feed(rec.level(), SystemClock.elapsedRealtime())
        }
        if (verdict == SilenceDetector.Verdict.GIVE_UP) {
            rec.cancel()
            recorder = null
            return fail("Didn't hear anything")
        }
        val file = rec.stop()
        recorder = null
        if (file == null) return fail("Too short, tap the mic and speak")
        goForeground(TEXT_WORKING, microphone = false)
        AskStore.update(ctx) { it.stopRecording(now()) }

        val events = Channel<Pair<String, Message>>(Channel.UNLIMITED)
        val stream = openEvents(api, events)
        try {
            val sent = upload(api, file)
            val tracker = AskReplyTracker()
            AskStore.update(ctx) { it.uploaded(sent.text, now()) }
            tracker.bind(sent.id).forEach { handle(it) }
            awaitAnswer(api, events, tracker)
        } finally {
            stream.cancel()
            events.close()
            file.delete()
        }
    }

    private suspend fun awaitAnswer(api: Api, events: Channel<Pair<String, Message>>, tracker: AskReplyTracker) {
        val ctx = applicationContext
        val wantAudio = SpokenSettings.get(ctx).autoPlay.value
        var answered = false
        var audio: String? = null
        var audioId = ""
        // 1) the answer text (90 s), 2) when auto-play is on: its spoken version (it follows as an edit)
        var deadline = SystemClock.elapsedRealtime() + AskState.REPLY_TIMEOUT_MS
        while (true) {
            val left = deadline - SystemClock.elapsedRealtime()
            val next = withTimeoutOrNull(left.coerceAtLeast(1)) { events.receiveCatching().getOrNull() }
            if (next == null) break
            val r = tracker.onEvent(next.first, next.second) ?: continue
            handle(r)
            if (r is AskReply.Answer) {
                if (!answered) deadline = SystemClock.elapsedRealtime() + AUDIO_WAIT_MS
                answered = true
                if (r.audioUrl != null) {
                    audio = r.audioUrl
                    audioId = r.id
                }
            }
            if (answered && (audio != null || !wantAudio)) break
        }
        if (!answered) return fail("No answer in time, check the chat")
        if (wantAudio && audio != null) play(api.resolve(audio), audioId)
    }

    private suspend fun handle(r: AskReply) {
        when (r) {
            is AskReply.Transcript -> AskStore.update(this) { it.transcribed(r.text) }
            is AskReply.Answer -> if (r.text.isNotBlank()) AskStore.update(this) { it.answered(r.text, now()) }
        }
    }

    private suspend fun play(url: String, id: String) {
        SpeechPlayer.play(this, id, url)
        var waited = 0
        while (SpeechPlayer.playing.value != null && waited < 600) { // 2 min at most
            delay(200)
            waited++
        }
    }

    private suspend fun fail(message: String) {
        AskStore.update(this) { it.failed(message, now()) }
    }

    private suspend fun upload(api: Api, file: File): Message {
        val staged = listOf(Staging.local(file, file.name, "audio/mp4"))
        val cid = UUID.randomUUID().toString()
        var wait = 1_500L
        repeat(3) { attempt ->
            try {
                return api.upload(staged, "", cid)
            } catch (e: Exception) {
                val retry = (e is ApiException && (e.code == 429 || e.code >= 500)) || (e is IOException && e !is ApiException)
                if (!retry || attempt == 2) throw e
                delay(wait)
                wait *= 3
            }
        }
        error("unreachable")
    }

    private fun openEvents(api: Api, out: Channel<Pair<String, Message>>): EventSource =
        api.events(null, object : EventSourceListener() {
            override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
                if (type != "message.created" && type != "message.edited") return
                val m = runCatching { parseMessage(JSONObject(data)) }.getOrNull() ?: return
                out.trySend(type to m)
            }

            override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
                Log.i(TAG, "event stream: ${response?.code ?: t?.message}")
            }
        })

    private fun describe(e: Exception): String = when {
        e is ApiException && e.code == 401 -> "Not paired, open Jarvis first"
        e is ApiException && e.code >= 500 -> "Server error (${e.code})"
        e is ApiException -> e.message ?: "Request failed"
        e is IOException -> "Offline? Can't reach Jarvis"
        else -> "Something went wrong"
    }

    private fun cancelAll() {
        session?.cancel()
        recorder?.cancel()
        recorder = null
        SpeechPlayer.stop()
        scope.launch {
            AskStore.save(this@AskService, AskState())
            stopSelf()
        }
    }

    override fun onDestroy() {
        recorder?.cancel()
        scope.cancel()
        super.onDestroy()
    }

    private fun goForeground(text: String, microphone: Boolean): Boolean {
        ensureChannel(this)
        fun pi(code: Int, action: String) = PendingIntent.getService(
            this, code, Intent(this, AskService::class.java).setAction(action), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val b = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_mic)
            .setContentTitle(text)
            .setOngoing(true)
            .setSilent(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
        if (text == TEXT_LISTENING) b.addAction(0, "Send", pi(1, ACTION_STOP))
        b.addAction(0, "Cancel", pi(2, ACTION_CANCEL))
        return try {
            ServiceCompat.startForeground(
                this, NOTIFICATION_ID, b.build(),
                if (microphone && Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
                else ServiceInfo.FOREGROUND_SERVICE_TYPE_MANIFEST,
            )
            true
        } catch (e: Exception) {
            Log.w(TAG, "cannot start the listening service: $e")
            false
        }
    }

    companion object {
        private const val TAG = "JarvisAsk"
        private const val CHANNEL = "ask_widget"
        private const val NOTIFICATION_ID = 9
        private const val AUDIO_WAIT_MS = 20_000L
        private const val TEXT_LISTENING = "Jarvis is listening…"
        private const val TEXT_WORKING = "Jarvis is working on it…"

        const val ACTION_TOGGLE = "io.github.jarvis.companion.ask.TOGGLE"
        const val ACTION_STOP = "io.github.jarvis.companion.ask.STOP"
        const val ACTION_CANCEL = "io.github.jarvis.companion.ask.CANCEL"

        private fun now() = System.currentTimeMillis()

        fun intent(ctx: Context, action: String) = Intent(ctx, AskService::class.java).setAction(action)

        fun micGranted(ctx: Context) =
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

        private fun ensureChannel(ctx: Context) {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            if (nm.getNotificationChannel(CHANNEL) == null) {
                nm.createNotificationChannel(NotificationChannel(CHANNEL, "Ask Jarvis widget", NotificationManager.IMPORTANCE_LOW))
            }
        }
    }
}

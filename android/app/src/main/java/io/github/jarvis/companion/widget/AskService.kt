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
import kotlinx.coroutines.CompletableDeferred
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
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var recorder: VoiceRecorder? = null
    private var session: Job? = null
    private var ticker: Job? = null
    @Volatile private var stopRequested = false
    @Volatile private var restart = false
    @Volatile private var t0 = 0L
    private var fgsType = ""

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action ?: ACTION_TOGGLE
        // every startForegroundService() must be answered with startForeground() within seconds
        val cur = AskStore.load(this)
        val ok = goForeground(if (cur.busy) cur.progress(now()) else TEXT_STARTING, microphone = session == null || recorder?.recording == true)
        if (!ok && session == null) {
            scope.launch { AskStore.update(this@AskService) { it.failed("Microphone not available, open Jarvis once to allow it", now()) } }
            stopSelf()
            return START_NOT_STICKY
        }
        when {
            action == ACTION_CANCEL -> cancelAll()
            session == null -> begin()
            // answer already shown (waiting for / playing its spoken version): the mic starts the next question
            action == ACTION_TOGGLE && !cur.busy && recorder == null -> {
                step("mic tapped after the answer: restarting")
                restart = true
                session?.cancel()
            }
            recorder?.recording == true && (action == ACTION_TOGGLE || action == ACTION_STOP) -> stopRequested = true // send what was said so far
            else -> scope.launch { AskStore.update(this@AskService) { it.busyTap(now()) } } // "Still working… ✕ to cancel"
        }
        return START_NOT_STICKY
    }

    /** Step log (`adb logcat -s JarvisAsk`): what happened, milliseconds since the mic tap. Never logs message text. */
    private fun step(what: String) {
        Log.i(TAG, "+${SystemClock.elapsedRealtime() - t0}ms $what")
    }

    private fun begin() {
        stopRequested = false
        restart = false
        t0 = SystemClock.elapsedRealtime()
        step("start (sdk ${Build.VERSION.SDK_INT})")
        ticker = startTicker()
        session = scope.launch {
            try {
                run()
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                step("failed: ${e.javaClass.simpleName} ${(e as? ApiException)?.code ?: ""}")
                AskStore.update(this@AskService) { it.failed(describe(e), now()) }
            } finally {
                recorder?.cancel()
                recorder = null
                SpeechPlayer.stop()
                ticker?.cancel()
                ticker = null
                session = null
                step("end, phase ${AskStore.load(this@AskService).phase}")
                if (restart) begin() else stopSelf()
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
        // no session was running, so whatever the store still holds is stale (an orphaned round trip must not block this one)
        AskStore.save(ctx, AskState().startRecording(now()))
        step("recording")
        val detector = SilenceDetector(SystemClock.elapsedRealtime())
        var verdict = SilenceDetector.Verdict.CONTINUE
        while (!stopRequested && verdict == SilenceDetector.Verdict.CONTINUE) {
            delay(100)
            verdict = detector.feed(rec.level(), SystemClock.elapsedRealtime())
        }
        if (verdict == SilenceDetector.Verdict.GIVE_UP) {
            rec.cancel()
            recorder = null
            step("no speech heard")
            return fail("Didn't hear anything")
        }
        val file = rec.stop()
        recorder = null
        step("recording stopped (${if (stopRequested) "tap" else verdict.name}), file ${file?.length() ?: 0} B")
        if (file == null) return fail("Too short, tap the mic and speak")
        AskStore.update(ctx) { it.stopRecording(now()) }
        goForeground("Sending…", microphone = false)

        val events = Channel<AskEvent>(Channel.UNLIMITED)
        // newest event id BEFORE sending: the stream resumes right after it, so the reply can't be missed or buried in a replay
        val baseline = try {
            api.messages(limit = 1).second
        } catch (e: Exception) {
            step("baseline failed: ${e.javaClass.simpleName} ${(e as? ApiException)?.code ?: ""}")
            null
        }
        step("baseline event id ${baseline ?: "none"}")
        val stream = openEvents(api, events, ResumePoint(baseline))
        try {
            val sent = upload(api, file)
            val tracker = AskReplyTracker()
            AskStore.update(ctx) { it.uploaded(sent.text, now()) }
            awaitAnswer(api, events, tracker, tracker.bind(sent.id))
        } finally {
            stream.cancel()
            events.close()
            file.delete()
        }
    }

    private suspend fun awaitAnswer(api: Api, events: Channel<AskEvent>, tracker: AskReplyTracker, early: List<AskReply>) {
        val ctx = applicationContext
        val wantAudio = SpokenSettings.get(ctx).autoPlay.value
        val wait = AskWait(wantAudio, SystemClock.elapsedRealtime())
        var audio: String? = null
        var audioId = ""
        var shown = false

        suspend fun reply(r: AskReply?) {
            when (r) {
                null -> return
                is AskReply.Transcript -> step("transcript, ${r.text.length} chars")
                is AskReply.Answer -> {
                    step("answer part, ${r.text.length} chars, audio ${r.audioUrl != null}")
                    if (r.text.isNotBlank() || r.audioUrl != null) wait.answer(r.audioUrl != null, SystemClock.elapsedRealtime())
                    if (r.audioUrl != null) {
                        audio = r.audioUrl
                        audioId = r.id
                    }
                }
            }
            handle(r)
        }
        early.forEach { reply(it) }
        // the decisions (how long to wait, when the answer is complete) live in AskWait
        while (true) {
            val t = SystemClock.elapsedRealtime()
            if (!shown && wait.complete(t)) {
                shown = true
                step("answer complete" + if (wantAudio && audio == null) ", waiting for its audio" else "")
                AskStore.update(ctx) { it.finished(now()) }
            }
            if (wait.done(t)) break
            val ev = withTimeoutOrNull(wait.nextWake(t).coerceAtLeast(1)) { events.receiveCatching().getOrNull() } ?: continue
            val at = SystemClock.elapsedRealtime()
            wait.frame(at)
            when (ev) {
                is AskEvent.Typing -> {
                    wait.typing(ev.active, at)
                    AskStore.update(ctx) { it.touched(now()) }
                }
                AskEvent.Alive -> AskStore.update(ctx) { it.touched(now()) }
                AskEvent.Reconnected -> wait.reconnected()
                is AskEvent.Deleted -> reply(tracker.onDeleted(ev.id))
                is AskEvent.Msg -> reply(tracker.onEvent(ev.type, ev.message))
            }
        }
        if (!wait.answered) {
            step("gave up: no answer")
            return fail("No answer in time. Open chat ›")
        }
        AskStore.update(ctx) { it.finished(now()) }
        val url = audio
        if (wantAudio && url != null) {
            step("playing the spoken answer")
            play(api.resolve(url), audioId)
        }
    }

    /** 1 Hz heartbeat while a round trip runs: fresh elapsed time on the widget and the notification. */
    private fun startTicker() = scope.launch {
        while (true) {
            delay(1_000)
            val st = AskStore.load(this@AskService)
            if (!st.busy) continue
            AskStore.redraw(this@AskService)
            goForeground(st.progress(now()), microphone = recorder?.recording == true)
        }
    }

    private suspend fun handle(r: AskReply) {
        when (r) {
            is AskReply.Transcript -> AskStore.update(this) { it.transcribed(r.text).touched(now()) }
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
                step("upload start (try ${attempt + 1}, ${file.length()} B)")
                return api.upload(staged, "", cid).also { step("upload done: HTTP 200, message ${it.id}") }
            } catch (e: Exception) {
                step("upload failed: ${(e as? ApiException)?.let { "HTTP ${it.code}" } ?: e.javaClass.simpleName}")
                val retry = (e is ApiException && (e.code == 429 || e.code >= 500)) || (e is IOException && e !is ApiException)
                if (!retry || attempt == 2) throw e
                delay(wait)
                wait *= 3
            }
        }
        error("unreachable")
    }

    /** `/events` with automatic reconnect: a dropped stream resumes after the last event seen instead of staying silent. */
    private fun openEvents(api: Api, out: Channel<AskEvent>, resume: ResumePoint): Job = scope.launch {
        var wait = 500L
        var opened = 0
        while (true) {
            val closed = CompletableDeferred<Unit>()
            step("event stream: connecting after id ${resume.last ?: "none"}")
            val source = api.events(resume.last, object : EventSourceListener() {
                override fun onOpen(eventSource: EventSource, response: Response) {
                    wait = 500L
                    step("event stream: open, HTTP ${response.code}")
                    if (opened++ > 0) out.trySend(AskEvent.Reconnected)
                }

                override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
                    id?.toLongOrNull()?.let { resume.seen(it) }
                    val json = runCatching { JSONObject(data) }.getOrNull()
                    val ev = when (type) {
                        "message.created", "message.edited" -> json?.let { j -> runCatching { parseMessage(j) }.getOrNull() }?.let {
                            if (type == "message.created") io.github.jarvis.companion.device.DeviceActionRunner.onMessage(applicationContext, it)
                            AskEvent.Msg(type, it)
                        }
                        "typing" -> AskEvent.Typing(json?.optBoolean("active") == true)
                        "message.deleted" -> AskEvent.Deleted(json?.optString("id").orEmpty())
                        else -> AskEvent.Alive
                    }
                    step("event $type" + when (ev) {
                        is AskEvent.Msg -> " ${ev.message.role} ${ev.message.id}, ${ev.message.text.length} chars"
                        is AskEvent.Typing -> " ${ev.active}"
                        else -> ""
                    })
                    if (ev != null) out.trySend(ev)
                }

                override fun onClosed(eventSource: EventSource) {
                    step("event stream: closed by the server")
                    closed.complete(Unit)
                }

                override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
                    // also fires when the service itself cancels the stream at the end of a round trip
                    step("event stream: ended (${t?.javaClass?.simpleName}: ${t?.message}, HTTP ${response?.code ?: "-"})")
                    closed.complete(Unit)
                }
            })
            try {
                closed.await()
            } finally {
                source.cancel()
            }
            delay(wait)
            wait = (wait * 2).coerceAtMost(5_000L)
        }
    }

    private fun describe(e: Exception): String = when {
        e is ApiException && e.code == 401 -> "Not paired, open Jarvis first"
        e is ApiException && e.code >= 500 -> "Server error (${e.code})"
        e is ApiException -> e.message ?: "Request failed"
        e is IOException -> "Offline? Can't reach Jarvis"
        else -> "Something went wrong"
    }

    private fun cancelAll() {
        step("cancelled by the user")
        restart = false
        ticker?.cancel()
        session?.cancel()
        recorder?.cancel()
        recorder = null
        SpeechPlayer.stop()
        AskStore.write(this, AskState()) // synchronously: nothing can overwrite it after this
        scope.launch(kotlinx.coroutines.NonCancellable) {
            AskStore.redraw(this@AskService)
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
        if (microphone) b.addAction(0, io.github.jarvis.companion.ui.AppLocale.wrap(this).getString(io.github.jarvis.companion.R.string.ui_send), pi(1, ACTION_STOP))
        b.addAction(0, io.github.jarvis.companion.ui.AppLocale.wrap(this).getString(io.github.jarvis.companion.R.string.cancel), pi(2, ACTION_CANCEL))
        return try {
            ServiceCompat.startForeground(
                this, NOTIFICATION_ID, b.build(),
                if (microphone && Build.VERSION.SDK_INT >= 30) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
                else ServiceInfo.FOREGROUND_SERVICE_TYPE_MANIFEST,
            )
            val type = if (microphone) "microphone (recording)" else "manifest (network phase)"
            if (type != fgsType) {
                fgsType = type
                step("foreground service type: $type")
            }
            true
        } catch (e: Exception) {
            fgsType = ""
            Log.w(TAG, "cannot start the listening service: $e")
            false
        }
    }

    companion object {
        private const val TAG = "JarvisAsk"
        private const val CHANNEL = "ask_widget"
        private const val NOTIFICATION_ID = 9
        private const val TEXT_STARTING = "Starting…"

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

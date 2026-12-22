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
import io.github.jarvis.companion.data.VpnHint
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.notify.AppVisibility
import io.github.jarvis.companion.share.Staging
import io.github.jarvis.companion.ui.appStrings
import io.github.jarvis.companion.ui.vpnActive
import io.github.jarvis.companion.voice.SpeechPlayer
import io.github.jarvis.companion.voice.SpokenSettings
import io.github.jarvis.companion.voice.VoiceRecorder
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.Response
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID

/** What a round trip starts with. The client id stays the same when it is sent again, so the server never gets it twice. */
private sealed interface AskWork {
    data object Listen : AskWork
    data class Voice(val file: File, val cid: String) : AskWork
    data class Say(val text: String, val cid: String) : AskWork
    /** A button of an earlier reply, tapped after its round trip was over. */
    data class Choose(val messageId: String, val actionId: String) : AskWork
}

/**
 * One question and its answer without opening the app, for the Talk overlay and the phone's assistant: records a memo
 * (foreground service, type microphone, started while the overlay is on screen) or takes a typed question, sends it
 * into the same conversation as the app's chat, collects transcript + answer from `/events`, plays the spoken reply
 * and writes every step into [AskStore]. Typed questions need no foreground service: the overlay is visible.
 */
class AskService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var recorder: VoiceRecorder? = null
    @Volatile private var session: Job? = null
    private var ticker: Job? = null
    @Volatile private var stopRequested = false
    private var wait: AskWait? = null
    @Volatile private var t0 = 0L
    private var fgsType = ""

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action ?: ACTION_TOGGLE
        val cur = AskStore.load(this)
        if (action == ACTION_TOGGLE) {
            // every startForegroundService() must be answered with startForeground() within seconds
            val text = if (cur.busy) cur.progress(now(), appStrings()) else appStrings().get(R.string.talk_starting)
            val ok = goForeground(text, microphone = session == null || recorder?.recording == true)
            if (!ok && session == null) {
                val why = if (micGranted(this)) AskError.MIC_BUSY else AskError.NO_MIC
                AskStore.write(this, AskState().failed(why, now()))
                stopSelf()
                return START_NOT_STICKY
            }
        }
        when (action) {
            ACTION_CANCEL -> cancelAll()
            ACTION_CLOSE -> close()
            ACTION_STOP_TURN -> stopTurn()
            ACTION_STOP -> if (recorder?.recording == true) stopRequested = true else if (session == null) stopSelf()
            ACTION_SAY -> intent?.getStringExtra(EXTRA_TEXT)?.takeIf { it.isNotBlank() }?.let { start(AskWork.Say(it.trim(), UUID.randomUUID().toString())) }
            ACTION_RESEND -> pending?.let { start(it) } ?: run { if (session == null) stopSelf() }
            ACTION_CHOOSE -> choose(intent?.getStringExtra(EXTRA_MESSAGE).orEmpty(), intent?.getStringExtra(EXTRA_ACTION).orEmpty())
            else -> when {
                session == null -> begin(AskWork.Listen)
                // answer already shown (waiting for / playing its spoken version): the mic starts the next question
                !cur.busy && recorder == null -> start(AskWork.Listen)
                recorder?.recording == true -> stopRequested = true // send what was said so far
                else -> scope.launch { AskStore.update(this@AskService) { it.busyTap(now()) } } // "Still working…"
            }
        }
        return START_NOT_STICKY
    }

    /** Drops the running round trip and begins [work] at once. */
    private fun start(work: AskWork) {
        if (session != null) step("starting over")
        drop()
        begin(work)
    }

    /**
     * Lets go of the running round trip without waiting for it: a blocked network call can take seconds to notice the
     * cancellation, and the next question must not wait for that. What is left of it finds it is not [session] any more.
     */
    private fun drop() {
        val old = session
        session = null
        old?.cancel()
        release()
    }

    /** Frees the microphone and the speaker. */
    private fun release() {
        recorder?.cancel()
        recorder = null
        SpeechPlayer.stop()
        ticker?.cancel()
        ticker = null
        wait = null
        AskStore.level.value = 0f
    }

    /** An approval or question button. A running round trip keeps listening for what follows; otherwise a new one does. */
    private fun choose(messageId: String, actionId: String) {
        when {
            actionId.startsWith(SAY) -> start(AskWork.Say(actionId.removePrefix(SAY), UUID.randomUUID().toString()))
            session == null || !AskStore.load(this).busy -> start(AskWork.Choose(messageId, actionId))
            else -> scope.launch {
                val api = Uploader.api(applicationContext) ?: return@launch
                try {
                    api.action(messageId, actionId)
                    wait?.hold(false, SystemClock.elapsedRealtime())
                    AskStore.update(this@AskService) { it.chosen(now()) }
                } catch (e: Exception) {
                    AskStore.update(this@AskService) { it.failed(describe(e), now()) }
                    session?.cancel()
                }
            }
        }
    }

    /** Step log (`adb logcat -s JarvisAsk`): what happened, milliseconds since the mic tap. Never logs message text. */
    private fun step(what: String) {
        Log.i(TAG, "+${SystemClock.elapsedRealtime() - t0}ms $what")
    }

    private fun begin(work: AskWork) {
        stopRequested = false
        t0 = SystemClock.elapsedRealtime()
        step("start (sdk ${Build.VERSION.SDK_INT})")
        ticker = startTicker()
        active = true
        // lazy: `session` must be set before the round trip can end and look at it
        val job = scope.launch(start = CoroutineStart.LAZY) {
            try {
                run(work)
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                ensureActive() // dropped meanwhile: its error is nobody's business
                step("failed: ${e.javaClass.simpleName} ${(e as? ApiException)?.code ?: ""}")
                AskStore.update(this@AskService) { it.failed(describe(e), now()) }
            }
        }
        session = job
        // not a `finally`: a job cancelled before its first step never runs its body
        job.invokeOnCompletion { if (session === job) over() }
        job.start()
    }

    /** The round trip came to its end by itself. */
    private fun over() {
        release()
        session = null
        active = false
        step("end, phase ${AskStore.load(this).phase}")
        stopSelf()
    }

    private suspend fun run(work: AskWork) {
        val api = Uploader.api(applicationContext) ?: return fail(AskError.NOT_PAIRED)
        when (work) {
            AskWork.Listen -> listen(api)
            is AskWork.Voice -> {
                AskStore.save(this, AskState().startRecording(now()).stopRecording(now()))
                exchange(api, work, null)
            }
            is AskWork.Say -> {
                AskStore.save(this, AskState().startText(work.text, now()))
                pending = work
                exchange(api, work, null)
            }
            is AskWork.Choose -> {
                AskStore.update(this) { it.chosen(now()) }
                exchange(api, work, null)
            }
        }
    }

    private suspend fun listen(api: Api) {
        val ctx = applicationContext
        if (inCall()) return fail(AskError.IN_CALL)
        val rec = VoiceRecorder(ctx)
        try {
            rec.start()
        } catch (e: Exception) {
            return fail(AskError.MIC_BUSY)
        }
        recorder = rec
        // no session was running, so whatever the store still holds is stale (an orphaned round trip must not block this one)
        AskStore.save(ctx, AskState().startRecording(now()))
        step("recording")
        // asked while the user speaks: the reply needs it later, and it shows early whether Jarvis can be reached at all
        val probe = scope.async { runCatching { baseline(api) } }
        val detector = SilenceDetector(SystemClock.elapsedRealtime())
        var verdict = SilenceDetector.Verdict.CONTINUE
        while (!stopRequested && verdict == SilenceDetector.Verdict.CONTINUE) {
            delay(100)
            val level = rec.level()
            AskStore.level.value = level
            verdict = detector.feed(level, SystemClock.elapsedRealtime())
            if (inCall()) {
                step("a call came in: recording dropped")
                rec.cancel()
                recorder = null
                return fail(AskError.IN_CALL)
            }
            val away = if (probe.isCompleted) probe.await().exceptionOrNull() as? Exception else null
            if (TalkLogic.abandonRecording(away != null, detector.heard)) {
                rec.cancel()
                recorder = null
                step("server not reachable")
                return fail(describe(away!!))
            }
        }
        AskStore.level.value = 0f
        if (verdict == SilenceDetector.Verdict.GIVE_UP) {
            rec.cancel()
            recorder = null
            step("no speech heard")
            return fail(AskError.NOTHING_HEARD)
        }
        val file = rec.stop()
        recorder = null
        step("recording stopped (${if (stopRequested) "tap" else verdict.name}), file ${file?.length() ?: 0} B")
        if (file == null) return fail(AskError.TOO_SHORT)
        val work = AskWork.Voice(file, UUID.randomUUID().toString())
        pending = work
        AskStore.update(ctx) { it.stopRecording(now()) }
        goForeground(appStrings().get(R.string.talk_sending), microphone = false)
        val known = probe.await()
        (known.exceptionOrNull() as? IOException)?.takeIf { it !is ApiException }?.let { throw it } // no point in uploading; "Try again" has the memo
        exchange(api, work, known.getOrNull())
    }

    /** Newest event id; one quick second try, so a network blip does not count as "not reachable". */
    private suspend fun baseline(api: Api): Long = try {
        api.messages(limit = 1).second
    } catch (e: IOException) {
        if (e is ApiException) throw e
        delay(700)
        api.messages(limit = 1).second
    }

    /** Sends [work] into the conversation and follows the reply. [known]: the event id taken while recording. */
    private suspend fun exchange(api: Api, work: AskWork, known: Long?) {
        val events = Channel<AskEvent>(Channel.UNLIMITED)
        // newest event id BEFORE sending: the stream resumes right after it, so the reply can't be missed or buried in a replay
        val baseline = known ?: try {
            baseline(api)
        } catch (e: ApiException) {
            step("baseline failed: ${e.code}")
            null
        }
        step("baseline event id ${baseline ?: "none"}")
        val stream = openEvents(api, events, ResumePoint(baseline))
        try {
            val tracker = AskReplyTracker()
            val early = when (work) {
                is AskWork.Choose -> {
                    api.action(work.messageId, work.actionId)
                    tracker.bind(work.messageId)
                }
                else -> {
                    val sent = send(work) { if (work is AskWork.Voice) uploadMemo(api, work) else api.chat((work as AskWork.Say).text, work.cid) }
                    pending = null
                    (work as? AskWork.Voice)?.file?.delete()
                    AskStore.update(applicationContext) { it.uploaded(sent.text, now()) }
                    tracker.bind(sent.id)
                }
            }
            awaitAnswer(api, events, tracker, early, work)
        } finally {
            stream.cancel()
            events.close()
        }
    }

    private fun inCall() = TalkAudio.inCall(this)

    private suspend fun awaitAnswer(api: Api, events: Channel<AskEvent>, tracker: AskReplyTracker, early: List<AskReply>, work: AskWork) {
        val ctx = applicationContext
        // the server speaks its answer to a spoken question only
        val wantAudio = work is AskWork.Voice && SpokenSettings.get(ctx).autoPlay.value
        val wait = AskWait(wantAudio, SystemClock.elapsedRealtime())
        this.wait = wait
        // after a button there may be nothing more to say (the work goes on by itself): settle instead of failing
        if (work is AskWork.Choose) wait.answer(false, SystemClock.elapsedRealtime())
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
                    wait.hold(r.choice?.blocking == true, SystemClock.elapsedRealtime())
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
            return fail(AskError.NO_ANSWER)
        }
        AskStore.update(ctx) { it.finished(now()) }
        if (AppVisibility.overlayVisible) AppVisibility.markSeen(tracker.ids)
        val url = audio
        if (wantAudio && url != null && !inCall()) {
            step("playing the spoken answer")
            play(api.resolve(url), audioId)
        }
    }

    /** 1 Hz heartbeat while a round trip runs: fresh elapsed time on the notification. */
    private fun startTicker() = scope.launch {
        while (true) {
            delay(1_000)
            val st = AskStore.load(this@AskService)
            if (!st.busy || fgsType.isEmpty()) continue
            goForeground(st.progress(now(), appStrings()), microphone = recorder?.recording == true)
        }
    }

    private suspend fun handle(r: AskReply) {
        when (r) {
            is AskReply.Transcript -> AskStore.update(this) { it.transcribed(r.text).touched(now()) }
            is AskReply.Answer -> if (r.text.isNotBlank()) AskStore.update(this) { it.answered(r.text, now(), r.choice) }
        }
    }

    private suspend fun play(url: String, id: String) {
        SpeechPlayer.play(this, id, url)
        var waited = 0
        while (SpeechPlayer.playing.value != null && waited < MAX_SPEECH_MS) {
            delay(200)
            waited += 200
        }
    }

    private suspend fun fail(error: AskError) {
        AskStore.update(this) { it.failed(error, now()) }
    }

    private suspend fun uploadMemo(api: Api, memo: AskWork.Voice): Message =
        api.upload(listOf(Staging.local(memo.file, memo.file.name, "audio/mp4")), "", memo.cid)

    /** Up to three tries; [call] sends the same client id every time. */
    private suspend fun send(work: AskWork, call: suspend () -> Message): Message {
        var wait = 1_500L
        repeat(3) { attempt ->
            try {
                step("send start (try ${attempt + 1}, ${(work as? AskWork.Voice)?.file?.length() ?: 0} B)")
                return call().also { step("send done: message ${it.id}") }
            } catch (e: Exception) {
                step("send failed: ${(e as? ApiException)?.let { "HTTP ${it.code}" } ?: e.javaClass.simpleName}")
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

    private fun describe(e: Exception): AskError = when {
        e is ApiException && e.code == 401 -> AskError.NOT_PAIRED
        e is ApiException && e.code in EXPIRED_CODES -> AskError.EXPIRED
        e is ApiException && e.code >= 500 -> AskError.SERVER
        e is ApiException -> AskError.OTHER
        e is IOException -> if (VpnHint.show(paired = true, connected = false, vpnActive = vpnActive(this))) AskError.VPN_OFF else AskError.OFFLINE
        else -> AskError.OTHER
    }

    private fun cancelAll() {
        step("cancelled by the user")
        wind(AskState())
    }

    /** The overlay left the screen: silence at once. The server finishes the answer, it lands in the chat as usual. */
    private fun close() {
        step("overlay closed")
        wind(AskStore.load(this).closed(now()))
    }

    /** Stop button: ends the speech, or the turn on the server while Jarvis is still working on it. */
    private fun stopTurn() {
        val st = AskStore.load(this)
        if (!st.busy) return wind(st)
        step("turn stopped by the user")
        scope.launch(kotlinx.coroutines.NonCancellable) { runCatching { Uploader.api(applicationContext)?.chatStop() } }
        wind(if (st.answer.isNotBlank()) st.copy(phase = AskPhase.ANSWER, since = now(), choice = null) else AskState())
    }

    /** Ends the round trip and leaves [rest] behind. */
    private fun wind(rest: AskState) {
        drop()
        active = false
        AskStore.write(this, rest)
        stopSelf()
        val app = applicationContext
        scope.launch(kotlinx.coroutines.NonCancellable) { AskStore.redraw(app) }
    }

    override fun onDestroy() {
        recorder?.cancel()
        active = false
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
        if (microphone) b.addAction(0, appStrings().get(R.string.ui_send), pi(1, ACTION_STOP))
        b.addAction(0, appStrings().get(R.string.cancel), pi(2, ACTION_CANCEL))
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
        private const val SAY = "say:"

        /** A long answer is read to the end; this only ends a playback that hangs. */
        private const val MAX_SPEECH_MS = 15 * 60_000

        /** Unknown, already answered or expired button (docs/app-api.md, `POST /actions`). */
        private val EXPIRED_CODES = setOf(404, 409, 410)

        const val ACTION_TOGGLE = "io.github.jarvis.companion.ask.TOGGLE"
        const val ACTION_STOP = "io.github.jarvis.companion.ask.STOP"
        const val ACTION_CANCEL = "io.github.jarvis.companion.ask.CANCEL"

        /** Overlay only (plain `startService` from the visible activity). */
        const val ACTION_CLOSE = "io.github.jarvis.companion.ask.CLOSE"
        const val ACTION_STOP_TURN = "io.github.jarvis.companion.ask.STOP_TURN"
        const val ACTION_SAY = "io.github.jarvis.companion.ask.SAY"
        const val ACTION_RESEND = "io.github.jarvis.companion.ask.RESEND"
        const val ACTION_CHOOSE = "io.github.jarvis.companion.ask.CHOOSE"
        const val EXTRA_TEXT = "text"
        const val EXTRA_MESSAGE = "message"
        const val EXTRA_ACTION = "action"

        /** A question that could not be sent; "Try again" sends exactly this one. */
        @Volatile private var pending: AskWork? = null
        val resendable: Boolean get() = pending != null

        /** A round trip is running in this process. */
        @Volatile var active = false
            private set

        private fun now() = System.currentTimeMillis()

        fun intent(ctx: Context, action: String) = Intent(ctx, AskService::class.java).setAction(action)

        fun micGranted(ctx: Context) =
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

        private fun ensureChannel(ctx: Context) {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            if (nm.getNotificationChannel(CHANNEL) == null) {
                nm.createNotificationChannel(NotificationChannel(CHANNEL, ctx.appStrings().get(R.string.w_talk), NotificationManager.IMPORTANCE_LOW))
            }
        }
    }
}

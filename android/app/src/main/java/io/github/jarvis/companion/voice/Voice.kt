package io.github.jarvis.companion.voice

import android.content.Context
import android.content.Intent
import android.media.MediaRecorder
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import io.github.jarvis.companion.share.Staging
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Records a voice memo (AAC in .m4a) into the outbox; the server transcribes it (whisper). */
class VoiceRecorder(private val ctx: Context) {
    private var recorder: MediaRecorder? = null
    private var file: File? = null
    private var startedAt = 0L
    private val focus = RecordingFocus(ctx)

    val recording get() = recorder != null

    /** Starts recording; throws when the microphone can't be opened (nothing is left behind then). */
    fun start() {
        if (recorder != null) return
        val name = "voice-memo-" + SimpleDateFormat("yyyyMMdd-HHmmss-SSS", Locale.ROOT).format(Date()) + ".m4a"
        val f = File(Staging.dir(ctx), name)
        // VOICE_RECOGNITION (no AGC/noise effects) is best for whisper; some phones refuse it, so fall back to MIC.
        focus.begin()
        val r = try {
            try {
                open(f, MediaRecorder.AudioSource.VOICE_RECOGNITION)
            } catch (_: Exception) {
                open(f, MediaRecorder.AudioSource.MIC)
            }
        } catch (e: Exception) {
            focus.end()
            throw e
        }
        recorder = r
        file = f
        startedAt = SystemClock.elapsedRealtime()
    }

    private fun open(f: File, source: Int): MediaRecorder {
        val r = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(ctx) else @Suppress("DEPRECATION") MediaRecorder()
        try {
            r.setAudioSource(source)
            r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            r.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            r.setAudioChannels(1)
            r.setAudioSamplingRate(44_100)
            r.setAudioEncodingBitRate(64_000)
            r.setOutputFile(f.path)
            r.prepare()
            r.start()
            return r
        } catch (e: Exception) {
            runCatching { r.reset() }
            r.release()
            f.delete()
            throw e
        }
    }

    /** Input level 0..1 since the last call (MediaRecorder.maxAmplitude), 0 when not recording. */
    fun level(): Float = (runCatching { recorder?.maxAmplitude ?: 0 }.getOrDefault(0) / 32_767f).coerceIn(0f, 1f)

    /** Stops and returns the memo, or null when it failed or was shorter than [MIN_MS] (accidental press). */
    fun stop(): File? {
        val r = recorder ?: return null
        focus.end()
        val f = file
        recorder = null
        file = null
        // stop() throws when nothing was captured yet (very short press); release() must run regardless
        val ok = runCatching { r.stop() }.isSuccess
        runCatching { r.release() }
        if (!ok || f == null || SystemClock.elapsedRealtime() - startedAt < MIN_MS) {
            f?.delete()
            return null
        }
        return f
    }

    fun cancel() {
        stop()?.delete()
    }

    companion object {
        const val MIN_MS = PushToTalk.MIN_MS
    }
}

/**
 * Speech → text with the platform recognizer, on-device when the phone offers it (Android 12+), else the
 * default recognition service. [available] is false on phones without any recognizer.
 */
class SpeechInput(
    private val ctx: Context,
    private val onPartial: (String) -> Unit,
    private val onResult: (String) -> Unit,
    private val onError: (String) -> Unit,
    /** Mic level 0..1 from the recognizer's RMS (about -2..10 dB), for the orb. */
    private val onLevel: (Float) -> Unit = {},
) {
    private var recognizer: SpeechRecognizer? = null
    private val focus = RecordingFocus(ctx)

    val available: Boolean
        get() = (Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(ctx)) ||
            SpeechRecognizer.isRecognitionAvailable(ctx)

    fun start() {
        stop()
        val r = when {
            Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(ctx) ->
                SpeechRecognizer.createOnDeviceSpeechRecognizer(ctx)
            SpeechRecognizer.isRecognitionAvailable(ctx) -> SpeechRecognizer.createSpeechRecognizer(ctx)
            else -> return onError("No speech recognizer on this phone; long-press the mic to send a voice memo")
        }
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) = onLevel(((rmsdB + 2f) / 12f).coerceIn(0f, 1f))
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onEvent(eventType: Int, params: Bundle?) {}
            override fun onPartialResults(partialResults: Bundle?) {
                best(partialResults)?.let(onPartial)
            }
            override fun onResults(results: Bundle?) {
                onResult(best(results).orEmpty())
                stop()
            }
            override fun onError(error: Int) {
                onError(
                    when (error) {
                        SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "Didn't catch that"
                        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Microphone permission needed"
                        SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "Speech recognition needs network"
                        else -> "Speech recognition failed ($error)"
                    },
                )
                stop()
            }
        })
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        BiasingWords.apply(intent, BiasingWords.parse(BiasingWords.setting(ctx)))
        recognizer = r
        focus.begin()
        r.startListening(intent)
    }

    fun stop() {
        recognizer?.let {
            runCatching { it.cancel() }
            it.destroy()
        }
        recognizer = null
        focus.end()
    }

    private fun best(b: Bundle?): String? =
        b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.takeIf { it.isNotBlank() }
}

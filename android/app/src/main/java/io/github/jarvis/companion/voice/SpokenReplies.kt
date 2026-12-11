package io.github.jarvis.companion.voice

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** When a spoken reply (server TTS, `Message.audioUrl`) starts on its own. Pure, for unit tests. */
object AutoPlay {
    /** A reply counts as the answer to a push-to-talk request sent this recently. */
    const val WINDOW_MS = 2 * 60 * 1000L

    /**
     * [pttSentAt]: when the last push-to-talk memo was sent (same clock as [now]; null = none pending);
     * [alreadyPlayed]: this message was auto-played before.
     */
    fun shouldPlay(
        enabled: Boolean,
        appVisible: Boolean,
        pttSentAt: Long?,
        now: Long,
        alreadyPlayed: Boolean,
        driving: Boolean = false,
    ): Boolean = enabled && appVisible && !alreadyPlayed &&
        (driving || (pttSentAt != null && now - pttSentAt in 0..WINDOW_MS))
}

/** "Auto-play spoken replies" (default on). */
class SpokenSettings private constructor(context: Context) {
    private val prefs = context.getSharedPreferences("spoken", Context.MODE_PRIVATE)
    private val _autoPlay = MutableStateFlow(prefs.getBoolean("auto_play", true))
    val autoPlay: StateFlow<Boolean> = _autoPlay

    fun setAutoPlay(on: Boolean) {
        prefs.edit().putBoolean("auto_play", on).apply()
        _autoPlay.value = on
    }

    companion object {
        @Volatile private var instance: SpokenSettings? = null
        fun get(context: Context): SpokenSettings =
            instance ?: synchronized(this) { instance ?: SpokenSettings(context.applicationContext).also { instance = it } }
    }
}

/** One spoken reply at a time (MediaPlayer, transient audio focus). [playing] is the message id being played. */
object SpeechPlayer {
    private val _playing = MutableStateFlow<String?>(null)
    val playing: StateFlow<String?> = _playing

    private var player: MediaPlayer? = null
    private var focus: AudioFocusRequest? = null
    private var audio: AudioManager? = null

    fun toggle(context: Context, messageId: String, url: String) {
        if (_playing.value == messageId) stop() else play(context, messageId, url)
    }

    fun play(context: Context, messageId: String, url: String) {
        stop()
        val am = context.applicationContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val attrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            .setAudioAttributes(attrs)
            .setOnAudioFocusChangeListener { change ->
                if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) stop()
            }
            .build()
        if (am.requestAudioFocus(req) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) return
        audio = am
        focus = req
        val mp = MediaPlayer()
        try {
            mp.setAudioAttributes(attrs)
            mp.setDataSource(url)
            mp.setOnPreparedListener { it.start() }
            mp.setOnCompletionListener { stop() }
            mp.setOnErrorListener { _, _, _ -> stop(); true }
            player = mp
            _playing.value = messageId
            mp.prepareAsync()
        } catch (e: Exception) {
            mp.release()
            player = null
            stop()
        }
    }

    fun stop() {
        player?.let { runCatching { it.stop() }; it.release() }
        player = null
        focus?.let { audio?.abandonAudioFocusRequest(it) }
        focus = null
        _playing.value = null
    }
}

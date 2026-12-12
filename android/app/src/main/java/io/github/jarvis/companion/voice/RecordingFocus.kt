package io.github.jarvis.companion.voice

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager

/** Platform side of audio focus, behind an interface so [RecordingFocus] is unit-testable. */
interface FocusControl {
    fun request()
    fun abandon()
}

/** Real focus via [AudioManager]: a transient-exclusive request makes well-behaved players pause, and resume on abandon. */
class AudioManagerFocus(ctx: Context) : FocusControl {
    private val am = ctx.applicationContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var req: AudioFocusRequest? = null

    override fun request() {
        val r = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE)
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            .setOnAudioFocusChangeListener { }
            .build()
        am.requestAudioFocus(r)
        req = r
    }

    override fun abandon() {
        req?.let { am.abandonAudioFocusRequest(it) }
        req = null
    }
}

/** "Pause media while recording" switch (default on). */
class RecordingFocusSettings private constructor(context: Context) {
    private val prefs = context.getSharedPreferences("recording_focus", Context.MODE_PRIVATE)

    var enabled: Boolean
        get() = prefs.getBoolean("enabled", true)
        set(v) = prefs.edit().putBoolean("enabled", v).apply()

    companion object {
        @Volatile private var instance: RecordingFocusSettings? = null
        fun get(context: Context): RecordingFocusSettings =
            instance ?: synchronized(this) {
                instance ?: RecordingFocusSettings(context.applicationContext).also { instance = it }
            }
    }
}

/** Holds audio focus for the length of one recording so music pauses and stays out of it. begin/end are idempotent. */
class RecordingFocus(private val control: FocusControl, private val enabled: () -> Boolean) {
    private var held = false

    constructor(ctx: Context) : this(AudioManagerFocus(ctx), { RecordingFocusSettings.get(ctx).enabled })

    fun begin() {
        if (held || !enabled()) return
        runCatching { control.request() }
        held = true
    }

    fun end() {
        if (!held) return
        held = false
        runCatching { control.abandon() }
    }
}

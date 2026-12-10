package io.github.jarvis.companion.assist

import android.service.voice.VoiceInteractionService
import android.speech.RecognitionService
import android.speech.SpeechRecognizer

/**
 * Makes Jarvis selectable as the phone's digital assistant (long-press power, assist gesture, headset button).
 * The work happens in [JarvisSession]; this service only has to exist and be bound by the system.
 */
class JarvisAssistService : VoiceInteractionService()

/** Android wants a recognition service next to a voice interaction service; Jarvis records through its own path. */
class StubRecognitionService : RecognitionService() {
    override fun onStartListening(recognizerIntent: android.content.Intent?, listener: Callback?) {
        listener?.error(SpeechRecognizer.ERROR_CLIENT)
    }

    override fun onCancel(listener: Callback?) {}

    override fun onStopListening(listener: Callback?) {}
}

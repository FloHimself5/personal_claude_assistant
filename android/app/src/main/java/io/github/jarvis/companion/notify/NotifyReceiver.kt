package io.github.jarvis.companion.notify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.app.RemoteInput
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.location.Uploader
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import java.util.UUID

/** Inline reply (RemoteInput → POST /chat) and card buttons (POST /actions, `say:` → POST /chat). */
class NotifyReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val ctx = context.applicationContext
        val mid = intent.getStringExtra(Notifier.EXTRA_MESSAGE_ID) ?: return
        val api = Uploader.api(ctx) ?: return
        val pending = goAsync()
        scope.launch {
            val status = try {
                when (intent.action) {
                    ACTION_REPLY -> {
                        val text = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(KEY_REPLY)?.toString()?.trim()
                        if (text.isNullOrEmpty()) null else {
                            api.chat(text, UUID.randomUUID().toString())
                            "Sent: $text"
                        }
                    }
                    ACTION_BUTTON -> {
                        val aid = intent.getStringExtra(EXTRA_ACTION_ID).orEmpty()
                        if (aid.startsWith("say:")) api.chat(aid.removePrefix("say:"), UUID.randomUUID().toString())
                        else api.action(mid, aid)
                        "Done"
                    }
                    else -> null
                }
            } catch (e: Exception) {
                when {
                    e is ApiException && e.code == 410 -> "This button has expired"
                    e is ApiException && e.code == 503 -> "Jarvis is starting or stopping; try again in the app"
                    else -> "Could not reach Jarvis: ${e.message ?: e}"
                }
            }
            status?.let { Notifier.done(ctx, mid, it) }
            pending.finish()
        }
    }

    companion object {
        const val ACTION_REPLY = "io.github.jarvis.companion.notify.REPLY"
        const val ACTION_BUTTON = "io.github.jarvis.companion.notify.BUTTON"
        const val EXTRA_ACTION_ID = "action_id"
        const val KEY_REPLY = "reply"
        private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
}

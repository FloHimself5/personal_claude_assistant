package io.github.jarvis.companion.notify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.app.RemoteInput
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.Notice
import io.github.jarvis.companion.location.Uploader
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import java.util.UUID

/**
 * Notification buttons: card buttons (POST /actions, `say:` → POST /chat), the quiz answer (typed → matching button
 * or chat), the inline reply to a sub-agent (POST /chat with `reply_to`), reminder Done / Snooze / Morgen.
 */
class NotifyReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val ctx = context.applicationContext
        when (intent.action) {
            ACTION_LIVE_SKIP -> return LiveNotifier.skip(ctx, intent.getStringExtra(LiveNotifier.EXTRA_LIVE_ID).orEmpty())
            ACTION_LIVE_TICK -> return LiveNotifier.refresh(ctx)
        }
        val mid = intent.getStringExtra(Notifier.EXTRA_MESSAGE_ID) ?: return
        val title = intent.getStringExtra(EXTRA_TITLE).orEmpty()
        val body = intent.getStringExtra(EXTRA_BODY).orEmpty()
        val note = Message(
            mid, "assistant", body, System.currentTimeMillis() / 1000.0,
            notice = Notice(
                intent.getStringExtra(EXTRA_KIND).orEmpty(), intent.getStringExtra(EXTRA_TIER).orEmpty(),
                intent.getStringExtra(Notifier.EXTRA_OPEN).orEmpty(), title, body,
            ),
        )
        if (intent.action == ACTION_SNOOZE_FIRE) {
            Notifier.repost(ctx, note)
            return
        }
        val api = Uploader.api(ctx) ?: return
        val pending = goAsync()
        scope.launch {
            val status = try {
                when (intent.action) {
                    ACTION_JOB_REPLY -> {
                        val text = typed(intent)
                        if (text == null) null else {
                            api.chat(text, UUID.randomUUID().toString(), replyTo = mid)
                            "Gesendet: $text"
                        }
                    }
                    ACTION_QUIZ_REPLY -> {
                        val text = typed(intent)
                        if (text == null) null else {
                            val hit = NotifyRules.matchOption(intent.getStringArrayExtra(EXTRA_OPTS)?.toList().orEmpty(), text)
                            if (hit != null) api.action(mid, hit) else api.chat(text, UUID.randomUUID().toString())
                            "Gesendet: $text"
                        }
                    }
                    ACTION_BUTTON -> {
                        val aid = intent.getStringExtra(EXTRA_ACTION_ID).orEmpty()
                        when (intent.getStringExtra(EXTRA_BTN)) {
                            "SNOOZE" -> {
                                Notifier.snooze(ctx, note)
                                "In ${NotifyRules.SNOOZE_MINUTES} min wieder da"
                            }
                            "TOMORROW" -> {
                                api.chat("Erinnere mich morgen: ${title.ifBlank { body }}", UUID.randomUUID().toString())
                                "Auf morgen verschoben"
                            }
                            else -> {
                                if (aid.startsWith("say:")) api.chat(aid.removePrefix("say:"), UUID.randomUUID().toString())
                                else if (aid.isNotEmpty()) api.action(mid, aid)
                                "Erledigt"
                            }
                        }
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
        const val ACTION_JOB_REPLY = "io.github.jarvis.companion.notify.JOB_REPLY"
        const val ACTION_QUIZ_REPLY = "io.github.jarvis.companion.notify.QUIZ_REPLY"
        const val ACTION_LIVE_SKIP = "io.github.jarvis.companion.notify.LIVE_SKIP"
        const val ACTION_LIVE_TICK = "io.github.jarvis.companion.notify.LIVE_TICK"
        const val ACTION_SNOOZE_FIRE = "io.github.jarvis.companion.notify.SNOOZE_FIRE"
        const val EXTRA_OPTS = "opts"
        const val EXTRA_BTN = "btn"
        const val EXTRA_TITLE = "title"
        const val EXTRA_BODY = "body"
        const val EXTRA_KIND = "kind"
        const val EXTRA_TIER = "tier"
        private fun typed(intent: Intent) =
            RemoteInput.getResultsFromIntent(intent)?.getCharSequence(KEY_REPLY)?.toString()?.trim()?.takeIf { it.isNotEmpty() }
        const val ACTION_BUTTON = "io.github.jarvis.companion.notify.BUTTON"
        const val EXTRA_ACTION_ID = "action_id"
        const val KEY_REPLY = "reply"
        private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
}

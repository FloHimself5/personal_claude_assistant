package io.github.jarvis.companion.notify

import io.github.jarvis.companion.ui.AppLocale
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.BackgroundSends
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.R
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
                            say(ctx, api, text, mid) ?: "Gesendet: $text"
                        }
                    }
                    ACTION_QUIZ_REPLY -> {
                        val text = typed(intent)
                        if (text == null) null else {
                            val hit = NotifyRules.matchOption(intent.getStringArrayExtra(EXTRA_OPTS)?.toList().orEmpty(), text)
                            (if (hit != null) { api.action(mid, hit); null } else say(ctx, api, text)) ?: "Gesendet: $text"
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
                                say(ctx, api, "Erinnere mich morgen: ${title.ifBlank { body }}") ?: "Auf morgen verschoben"
                            }
                            else -> {
                                val later = if (aid.startsWith("say:")) say(ctx, api, aid.removePrefix("say:")) else null
                                if (!aid.startsWith("say:") && aid.isNotEmpty()) api.action(mid, aid)
                                later ?: "Erledigt"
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

        /** Sends [text] to the chat; without a connection it is kept and sent later: then the line to show, else null. */
        private suspend fun say(ctx: Context, api: Api, text: String, replyTo: String? = null): String? {
            val op = BackgroundSends.reply(UUID.randomUUID().toString(), text, replyTo, System.currentTimeMillis())
            try {
                BackgroundSends.sendReply(api, op)
                return null
            } catch (e: Exception) {
                if (!OfflineLogic.isOffline(e)) throw e
                BackgroundSends.keep(ctx, op)
                return AppLocale.wrap(ctx).getString(R.string.notif_reply_later, text)
            }
        }

        private fun typed(intent: Intent) =
            RemoteInput.getResultsFromIntent(intent)?.getCharSequence(KEY_REPLY)?.toString()?.trim()?.takeIf { it.isNotEmpty() }
        const val ACTION_BUTTON = "io.github.jarvis.companion.notify.BUTTON"
        const val EXTRA_ACTION_ID = "action_id"
        const val KEY_REPLY = "reply"
        private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
}

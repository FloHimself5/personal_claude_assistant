package io.github.jarvis.companion.widget

import android.content.Context
import android.content.Intent
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.GlanceTheme
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.Action
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.action.actionStartService
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R

/**
 * Search-bar widget with a voice round trip inside it: the bar text opens the chat with the keyboard, the mic
 * records in [AskService] (no app), then the widget shows the transcript and Jarvis's answer ([AskState]).
 * 4x1 shows the first lines, taller sizes scroll the whole answer.
 */
class AskWidget : GlanceAppWidget() {
    override val sizeMode: SizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { AskBar() } }
    }

    private fun openChat(ctx: Context, action: String = MainActivity.ACTION_ASK) =
        Intent(ctx, MainActivity::class.java).setAction(action)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

    private fun service(ctx: Context, action: String): Action =
        actionStartService(AskService.intent(ctx, action), isForegroundService = true)

    @Composable
    private fun AskBar() {
        currentState(STAMP) // subscribe: AskStore bumps it on every step
        val ctx = LocalContext.current
        val st = AskStore.load(ctx)
        val tall = LocalSize.current.height >= TALL_DP.dp
        val chat = actionStartActivity(openChat(ctx))
        // no microphone permission yet: the one case that opens the app (its permission flow)
        val mic = if (AskService.micGranted(ctx)) service(ctx, AskService.ACTION_TOGGLE) else actionStartActivity(openChat(ctx, MainActivity.ACTION_MEMO))
        val bg = GlanceModifier.fillMaxSize().padding(horizontal = 6.dp, vertical = 4.dp).background(ImageProvider(R.drawable.bg_glass_pill))
        when (st.phase) {
            AskPhase.IDLE -> Bar(bg, ctx.getString(R.string.widget_ask_hint), Glass.muted, chat, mic, R.drawable.ic_widget_orb_glow, Glass.accent)
            AskPhase.LISTENING, AskPhase.SENDING, AskPhase.THINKING, AskPhase.STREAMING -> Row(bg, verticalAlignment = Alignment.CenterVertically) {
                val now = System.currentTimeMillis()
                val streaming = st.phase == AskPhase.STREAMING
                Image(ImageProvider(R.drawable.ic_widget_orb_glow), "Jarvis", GlanceModifier.size(44.dp).padding(start = 2.dp))
                Column(GlanceModifier.defaultWeight().padding(start = 6.dp).clickable(if (st.phase == AskPhase.LISTENING) service(ctx, AskService.ACTION_TOGGLE) else chat)) {
                    Text(st.progress(now), style = TextStyle(fontSize = 16.sp, color = Glass.text), maxLines = 1)
                    if (streaming && st.answer.isNotBlank()) Text(st.answer, style = Glass.t(Glass.text, 13), maxLines = if (tall) 6 else 1)
                    else if (st.transcript.isNotBlank()) Text("You: ${st.transcript}", style = Glass.t(Glass.muted, 12), maxLines = if (tall) 3 else 1)
                }
                // mic: listening → send now; later → "Still working…" (handled by the service), never ignored
                Image(ImageProvider(R.drawable.ic_mic), if (st.phase == AskPhase.LISTENING) "Send" else "Talk to Jarvis", GlanceModifier.size(44.dp).padding(10.dp).clickable(service(ctx, AskService.ACTION_TOGGLE)), colorFilter = ColorFilter.tint(if (st.phase == AskPhase.LISTENING) Glass.warn else Glass.muted))
                Text("✕", modifier = GlanceModifier.padding(horizontal = 12.dp, vertical = 8.dp).clickable(service(ctx, AskService.ACTION_CANCEL)), style = TextStyle(fontSize = 18.sp, color = Glass.muted))
            }
            AskPhase.ERROR -> Bar(bg, st.error.ifBlank { "Something went wrong" } + " · Open chat ›", Glass.warn, chat, mic, R.drawable.ic_widget_orb_glow, Glass.accent, lines = 2)
            AskPhase.ANSWER -> if (tall) AnswerTall(bg, st, chat, mic) else Row(bg, verticalAlignment = Alignment.CenterVertically) {
                Image(ImageProvider(R.drawable.ic_widget_orb_glow), "Jarvis", GlanceModifier.size(44.dp).padding(start = 2.dp))
                Text(st.answer, modifier = GlanceModifier.defaultWeight().padding(horizontal = 6.dp).clickable(chat), style = TextStyle(fontSize = 13.sp, color = Glass.text), maxLines = 2)
                Image(ImageProvider(R.drawable.ic_mic), "Talk to Jarvis", GlanceModifier.size(44.dp).padding(10.dp).clickable(mic), colorFilter = ColorFilter.tint(Glass.accent))
            }
        }
    }

    @Composable
    private fun Bar(bg: GlanceModifier, text: String, color: androidx.glance.unit.ColorProvider, onText: Action, onMic: Action, orb: Int, micTint: androidx.glance.unit.ColorProvider, lines: Int = 1) {
        Row(bg.clickable(onText), verticalAlignment = Alignment.CenterVertically) {
            Image(ImageProvider(orb), "Jarvis", GlanceModifier.size(44.dp).padding(start = 2.dp))
            Text(text, modifier = GlanceModifier.defaultWeight().padding(start = 6.dp), style = TextStyle(fontSize = if (lines > 1) 13.sp else 16.sp, color = color), maxLines = lines)
            Image(ImageProvider(R.drawable.ic_mic), "Talk to Jarvis", GlanceModifier.size(44.dp).padding(10.dp).clickable(onMic), colorFilter = ColorFilter.tint(micTint))
        }
    }

    @Composable
    private fun AnswerTall(bg: GlanceModifier, st: AskState, onChat: Action, onMic: Action) {
        Column(bg.padding(horizontal = 8.dp, vertical = 6.dp)) {
            LazyColumn(GlanceModifier.fillMaxWidth().defaultWeight()) {
                if (st.transcript.isNotBlank()) item { Text("You: ${st.transcript}", style = Glass.t(Glass.muted, 12), modifier = GlanceModifier.padding(bottom = 4.dp)) }
                items(AskText.paragraphs(st.answer)) { p -> Text(p, style = TextStyle(fontSize = 14.sp, color = Glass.text), modifier = GlanceModifier.padding(bottom = 4.dp)) }
            }
            Spacer(GlanceModifier.height(2.dp))
            Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("Open chat ›", modifier = GlanceModifier.defaultWeight().clickable(onChat), style = Glass.mono(Glass.accent, 12))
                Image(ImageProvider(R.drawable.ic_mic), "Talk to Jarvis", GlanceModifier.size(36.dp).padding(8.dp).clickable(onMic), colorFilter = ColorFilter.tint(Glass.accent))
            }
        }
    }

    private companion object {
        const val TALL_DP = 90
    }
}

/** Splits an answer into scrollable blocks (LazyColumn items). */
object AskText {
    fun paragraphs(text: String): List<String> =
        text.split(Regex("\n\\s*\n|\n")).map { it.trim() }.filter { it.isNotEmpty() }.ifEmpty { listOf(text) }

    /** The transcript inside the server's voice-memo echo (`🎙️ "…"`, an assistant message), null for anything else. */
    fun echo(text: String): String? = ECHO.matchEntire(text.trim())?.groupValues?.get(1)?.trim()?.ifEmpty { null }

    private val ECHO = Regex("^\uD83C\uDF99\uFE0F?\\s*\"(.*)\"$", RegexOption.DOT_MATCHES_ALL)
}

class AskReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = AskWidget()
}

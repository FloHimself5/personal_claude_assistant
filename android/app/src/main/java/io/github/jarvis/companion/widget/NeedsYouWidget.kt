package io.github.jarvis.companion.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.Action
import androidx.glance.action.ActionParameters
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.width
import androidx.glance.semantics.contentDescription
import androidx.glance.semantics.semantics
import androidx.glance.text.Text
import io.github.jarvis.companion.R

/**
 * "Needs you" (4x2): Jarvis waits for an answer. It only says so and how many; the question itself appears with "Show
 * message text on widgets". It never answers: "View" opens the sheet with the full text and its buttons.
 */
class NeedsYouWidget : GlanceAppWidget() {
    override val sizeMode: SizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { Content() } }
    }

    @Composable
    private fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val store = WidgetStore.get(ctx)
        if (store.feedOff(NeedsYou.FEED)) return Calm(L(R.string.needs_off), null)
        val face = NeedsYouLogic.face(NeedsYou.known(ctx), NeedsYou.laterMap(ctx), WidgetPrivacy.showText(ctx), System.currentTimeMillis(), strs())
        if (!face.waiting) return Calm(face.headline, asOf(NeedsYou.FEED))
        val view = actionStartActivity(TalkActivity.intent(ctx, TalkMode.QUESTION))
        val height = LocalSize.current.height
        // one row high: no room for two buttons, the whole card opens the question
        val roomy = height >= ROOMY_DP.dp
        Column(
            GlanceModifier.fillMaxSize().background(ImageProvider(Glass.askCard)).padding(horizontal = 16.dp, vertical = 8.dp).clickable(view),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            val meta = listOfNotNull(face.more, asOf(NeedsYou.FEED)).joinToString(" · ")
            if (face.title != null) {
                Text(face.headline, style = Glass.t(Glass.warn, 12), maxLines = 1)
                Text(face.title, style = Glass.t(Glass.text, 15, bold = true), maxLines = if (height >= TALL_DP.dp) 3 else 1)
            } else {
                Text(face.headline, style = Glass.t(Glass.warn, 16, bold = true), maxLines = 2)
            }
            if (meta.isNotEmpty()) Text(meta, style = Glass.t(Glass.muted, 11), maxLines = 1)
            if (roomy) {
                Spacer(GlanceModifier.height(4.dp))
                Row(GlanceModifier.fillMaxWidth()) {
                    WidgetButton(L(R.string.needs_view), view, strong = true)
                    Spacer(GlanceModifier.width(8.dp))
                    WidgetButton(L(R.string.needs_later), actionRunCallback<LaterAction>(), label = L(R.string.needs_later_label))
                }
            }
        }
    }

    /** Nothing to do: one quiet line. */
    @Composable
    private fun Calm(text: String, note: String?) {
        val ctx = LocalContext.current
        GlassCard(GlanceModifier.clickable(actionStartActivity(goToTab(ctx, "inbox")))) {
            Text(text, style = Glass.t(Glass.muted, 14), maxLines = 2)
            note?.let { Text(it, style = Glass.t(Glass.muted, 11), maxLines = 1) }
        }
    }

    private companion object {
        /** From here on there is room for the buttons (48 dp) under a line of text. */
        const val ROOMY_DP = 96
        const val TALL_DP = 150
    }
}

/** Round text button for widgets: the pill is 40 dp, the area that reacts 48 dp. */
@Composable
internal fun WidgetButton(text: String, action: Action, strong: Boolean = false, label: String = text) {
    Box(GlanceModifier.height(48.dp).clickable(action).semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        val look = if (strong) GlanceModifier.background(Glass.accent).cornerRadius(20.dp) else GlanceModifier.background(ImageProvider(Glass.pill))
        Box(look.height(40.dp).padding(horizontal = 18.dp), contentAlignment = Alignment.Center) {
            Text(text, style = Glass.t(if (strong) Glass.onAccent else Glass.text, 14, bold = true), maxLines = 1)
        }
    }
}

class LaterAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) = NeedsYou.later(context)
}

class NeedsYouReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NeedsYouWidget()
}

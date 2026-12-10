package io.github.jarvis.companion.widget

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.Action
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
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
import androidx.glance.text.FontFamily
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.parseHome
import io.github.jarvis.companion.data.LearnWidgetLogic
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.ui.Jarvis
import org.json.JSONObject

/** "Jarvis Core" look for the glass widgets: colours from [Jarvis] (Theme.kt), not Material You. */
internal object Glass {
    val text = ColorProvider(Jarvis.Text)
    val muted = ColorProvider(Jarvis.TextMuted)
    val accent = ColorProvider(Jarvis.Accent)
    val warn = ColorProvider(Jarvis.Warn)
    val ok = ColorProvider(Jarvis.Ok)
    val divider = ColorProvider(Color(0x2E8CDCFF))

    fun t(color: ColorProvider = text, size: Int = 13, bold: Boolean = false) =
        TextStyle(color = color, fontSize = size.sp, fontWeight = if (bold) FontWeight.Medium else FontWeight.Normal)

    /** Mono style for chips and numbers. */
    fun mono(color: ColorProvider = accent, size: Int = 11) =
        TextStyle(color = color, fontSize = size.sp, fontWeight = FontWeight.Medium, fontFamily = FontFamily.Monospace)
}

internal fun goToTab(ctx: Context, tab: String) =
    Intent(ctx, MainActivity::class.java).setAction(MainActivity.ACTION_GOTO).putExtra(MainActivity.EXTRA_TAB, tab)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

@Composable
internal fun GlassCard(
    modifier: GlanceModifier = GlanceModifier,
    pill: Boolean = false,
    pad: Int = 12,
    content: @Composable () -> Unit,
) {
    Column(
        modifier.fillMaxSize()
            .background(ImageProvider(if (pill) R.drawable.bg_glass_pill else R.drawable.bg_glass_card))
            .padding(horizontal = (pad + 2).dp, vertical = pad.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) { content() }
}

/** Small mono pill: [kind] picks the colour (accent / warn / ok / off). */
@Composable
internal fun Chip(text: String, kind: String = "accent", modifier: GlanceModifier = GlanceModifier) {
    val (bg, fg) = when (kind) {
        "warn" -> R.drawable.bg_chip_warn to Glass.warn
        "ok" -> R.drawable.bg_chip_ok to Glass.ok
        "off" -> R.drawable.bg_chip_off to Glass.muted
        else -> R.drawable.bg_chip to Glass.accent
    }
    Box(modifier.background(ImageProvider(bg)).padding(horizontal = 8.dp, vertical = 2.dp)) {
        Text(text, style = Glass.mono(fg), maxLines = 1)
    }
}

@Composable
internal fun Divider() {
    Box(GlanceModifier.fillMaxWidth().height(1.dp).background(Glass.divider)) {}
}

@Composable
private fun Hint(text: String) = Text(text, style = Glass.t(Glass.muted), maxLines = 2)

private fun feedModel(ctx: Context, name: String): Pair<String?, Boolean> =
    WidgetStore.get(ctx).let { it.feed(name) to it.feedOff(name) }

abstract class FeedWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { androidx.glance.GlanceTheme { Content() } }
    }

    @Composable
    abstract fun Content()
}

// ---- M1 Agents (4x1) ----

class AgentsWidget : FeedWidget() {
    @Composable
    override fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val (raw, off) = feedModel(ctx, WidgetStore.FEED_JOBS)
        val s = raw?.let { runCatching { AgentsLogic.parse(it) }.getOrNull() }
        GlassCard(GlanceModifier.clickable(actionStartActivity(goToTab(ctx, "jarvis")))) {
            when {
                off -> Hint("Sub-agents are off on the server")
                s == null -> Hint("Open Jarvis to load agents")
                else -> Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(GlanceModifier.defaultWeight()) {
                        Text(AgentsLogic.line(s), style = Glass.t(Glass.text, 14, bold = true), maxLines = 1)
                        AgentsLogic.more(s)?.let { Text(it, style = Glass.t(Glass.muted, 11), maxLines = 1) }
                    }
                    AgentsLogic.chip(s)?.let { Chip(it, "warn") }
                }
            }
        }
    }
}

class AgentsReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = AgentsWidget()
}

// ---- M2 Messages (4x1) ----

class MessagesWidget : FeedWidget() {
    @Composable
    override fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val (raw, off) = feedModel(ctx, WidgetStore.FEED_MESSAGE)
        val parsed = raw != null
        val m = raw?.let { runCatching { MessageLogic.parse(it) }.getOrNull() }
        GlassCard(GlanceModifier.clickable(actionStartActivity(goToTab(ctx, "jarvis")))) {
            when {
                off -> Hint("Messages are off on the server")
                !parsed -> Hint("Open Jarvis to load messages")
                m == null -> Hint("No messages yet")
                else -> Column(GlanceModifier.fillMaxWidth()) {
                    Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text(m.person, modifier = GlanceModifier.defaultWeight(), style = Glass.t(Glass.text, 14, bold = true), maxLines = 1)
                        if (m.unread) Chip("new")
                    }
                    Text(MessageLogic.snippet(m.text), style = Glass.t(Glass.muted, 12), maxLines = 1)
                }
            }
        }
    }
}

class MessagesReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = MessagesWidget()
}

// ---- M4 Parked car (2x1) ----

class ParkingWidget : FeedWidget() {
    @Composable
    override fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val (raw, off) = feedModel(ctx, WidgetStore.FEED_PARKING)
        val spot = raw?.let { runCatching { ParkingLogic.parse(it) }.getOrNull() }
        val open: Action = if (spot != null && spot.mapsUrl.startsWith("https://")) {
            actionStartActivity(Intent(Intent.ACTION_VIEW, Uri.parse(spot.mapsUrl)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } else {
            actionStartActivity(goToTab(ctx, "jarvis"))
        }
        GlassCard(GlanceModifier.clickable(open), pad = 8) {
            when {
                off -> Hint("Parking is off on the server")
                raw == null -> Hint("Open Jarvis to load")
                spot == null -> Hint("No parking spot yet")
                else -> Column(GlanceModifier.fillMaxWidth()) {
                    Text(ParkingLogic.title(spot, System.currentTimeMillis()), style = Glass.t(Glass.text, 13, bold = true), maxLines = 1)
                    Text(ParkingLogic.detail(spot), style = Glass.t(Glass.muted, 11), maxLines = 1)
                }
            }
        }
    }
}

class ParkingReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ParkingWidget()
}

// ---- M5 Daily briefing (4x2) ----

class BriefingWidget : FeedWidget() {
    @Composable
    override fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val (raw, off) = feedModel(ctx, WidgetStore.FEED_BRIEFING)
        val b = raw?.let { runCatching { BriefingLogic.parse(it) }.getOrNull() }
        GlassCard(GlanceModifier.clickable(actionStartActivity(goToTab(ctx, "today")))) {
            Column(GlanceModifier.fillMaxWidth()) {
                Text("What matters today", style = Glass.mono(Glass.accent, 12), maxLines = 1)
                Spacer(GlanceModifier.height(4.dp))
                when {
                    off -> Hint("The briefing is off on the server")
                    b == null -> Hint("Open Jarvis to load the briefing")
                    b.items.isEmpty() -> Text(BriefingLogic.empty(b), style = Glass.t(Glass.muted, 14))
                    else -> b.items.forEachIndexed { i, item ->
                        Row(GlanceModifier.fillMaxWidth().padding(vertical = 2.dp)) {
                            Text("${i + 1}", modifier = GlanceModifier.width(16.dp), style = Glass.mono(Glass.accent, 12))
                            Text(item, style = Glass.t(Glass.text, 13), maxLines = 2)
                        }
                    }
                }
            }
        }
    }
}

class BriefingReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = BriefingWidget()
}

// ---- H2 Rooms + plugs (4x2) ----

class RoomsWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { androidx.glance.GlanceTheme { Content() } }
    }

    @Composable
    private fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val (raw, off) = feedModel(ctx, WidgetStore.FEED_HOME)
        val home = raw?.let { runCatching { parseHome(JSONObject(it)) }.getOrNull() }
        val slots = RoomsLogic.slots(LocalSize.current.height.value.toInt())
        GlassCard(GlanceModifier.clickable(actionStartActivity(goToTab(ctx, "home"))), pad = 10) {
            when {
                off -> Hint("Smart home is off on the server")
                home == null -> Hint("Open Jarvis to load your rooms")
                else -> {
                    val rows = RoomsLogic.rows(home)
                    if (rows.isEmpty()) Hint("No rooms found")
                    rows.take(slots).forEach { r ->
                        Row(GlanceModifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(RoomsLogic.icon(r), modifier = GlanceModifier.width(26.dp), style = Glass.t(Glass.text, 15))
                            Text(r.name, modifier = GlanceModifier.defaultWeight(), style = Glass.t(Glass.text, 13, bold = true), maxLines = 1)
                            Text(RoomsLogic.value(r), modifier = GlanceModifier.padding(end = 8.dp), style = Glass.mono(if (r.on) Glass.accent else Glass.muted, 12), maxLines = 1)
                            Chip(
                                RoomsLogic.pill(r),
                                if (r.on) "accent" else "off",
                                GlanceModifier.clickable(
                                    actionRunCallback<RoomToggleAction>(
                                        actionParametersOf(ROOM_ID to r.id, ROOM_KIND to r.kind, ROOM_ON to r.on),
                                    ),
                                ),
                            )
                        }
                    }
                    if (rows.size > slots) Text("+${rows.size - slots} more", style = Glass.t(Glass.muted, 11))
                }
            }
        }
    }

    companion object {
        val ROOM_ID = ActionParameters.Key<String>("room")
        val ROOM_KIND = ActionParameters.Key<String>("kind")
        val ROOM_ON = ActionParameters.Key<Boolean>("on")
    }
}

/** Flips one room / plug through `POST /home`, then reloads the home feed. */
class RoomToggleAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[RoomsWidget.ROOM_ID] ?: return
        val kind = parameters[RoomsWidget.ROOM_KIND] ?: "room"
        val on = parameters[RoomsWidget.ROOM_ON] ?: false
        val api = Uploader.api(context) ?: return
        val store = WidgetStore.get(context)
        try {
            api.homeAction(RoomsLogic.toggleBody(RoomRow(id, kind, "", on, null, null)))
            store.saveFeed(WidgetStore.FEED_HOME, api.rawHome(true))
        } catch (e: Exception) {
            android.util.Log.i("JarvisWidgets", "room toggle failed: $e")
        }
        WidgetWork.redraw(context)
    }
}

class RoomsReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = RoomsWidget()
}

// ---- Learn (4x1): streak, cards due, "▶ 5 min" starts the session ----

class LearnWidget : FeedWidget() {
    @Composable
    override fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val (raw, off) = feedModel(ctx, WidgetStore.FEED_LEARN)
        val t = raw?.let { runCatching { LearnWidgetLogic.parse(it) }.getOrNull() }
        GlassCard(GlanceModifier.clickable(actionStartActivity(goToTab(ctx, "learn")))) {
            when {
                off -> Hint("Learning is off on the server")
                t == null -> Hint("Open Jarvis to load")
                else -> Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(GlanceModifier.defaultWeight()) {
                        Text(LearnWidgetLogic.title(t), style = Glass.t(Glass.text, 14, bold = true), maxLines = 1)
                        Text(LearnWidgetLogic.detail(t), style = Glass.t(Glass.muted, 11), maxLines = 1)
                    }
                    Chip(LearnWidgetLogic.ACTION, modifier = GlanceModifier.clickable(actionStartActivity(goToTab(ctx, "learn_session"))))
                }
            }
        }
    }
}

class LearnReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = LearnWidget()
}

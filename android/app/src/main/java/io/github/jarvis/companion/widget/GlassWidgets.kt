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
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.width
import androidx.glance.semantics.contentDescription
import androidx.glance.semantics.semantics
import androidx.glance.text.FontFamily
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.parseHome
import io.github.jarvis.companion.data.LearnLogic
import io.github.jarvis.companion.data.LearnWidgetLogic
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.ui.Appearance
import io.github.jarvis.companion.ui.Palette
import io.github.jarvis.companion.ui.Palettes
import io.github.jarvis.companion.ui.front.FrontPalette
import io.github.jarvis.companion.ui.ThemeMode
import org.json.JSONObject

/**
 * "Jarvis Core" look for the glass widgets: colours from the app's palette, not Material You. With the theme on
 * "system" both sets travel with the widget and the launcher picks one, so a day/night switch needs no redraw.
 */
internal object Glass {
    private val followsSystem get() = Appearance.mode == ThemeMode.SYSTEM

    private fun color(pick: (Palette) -> Long): ColorProvider {
        fun of(dark: Boolean) = Color(pick(Palettes.resolve(Appearance.accent, dark)))
        return if (followsSystem) androidx.glance.color.ColorProvider(day = of(false), night = of(true)) else ColorProvider(of(Appearance.dark))
    }

    private fun shape(system: Int, light: Int, dark: Int) = if (followsSystem) system else if (Appearance.dark) dark else light

    val text get() = color { it.text }
    val muted get() = color { it.textMuted }
    val accent get() = color { it.accent }
    val onAccent get() = color { it.onAccent }
    val warn get() = color { it.warn }
    val ok get() = color { it.ok }
    /** The front page's (and kiosk's) tile: surface and edge. */
    val tile get() = color { FrontPalette.of(it, Appearance.accent.hue).high }
    val tileEdge get() = color { FrontPalette.of(it, Appearance.accent.hue).edge }
    val divider get() = color { it.borderSoft }

    val card get() = shape(R.drawable.bg_glass_card_system, R.drawable.bg_glass_card_light, R.drawable.bg_glass_card)
    /** The card with a yellow edge: something waits for an answer. */
    val askCard get() = shape(R.drawable.bg_glass_card_ask_system, R.drawable.bg_glass_card_ask_light, R.drawable.bg_glass_card_ask)
    val pill get() = shape(R.drawable.bg_glass_pill_system, R.drawable.bg_glass_pill_light, R.drawable.bg_glass_pill)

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
            .background(ImageProvider(if (pill) Glass.pill else Glass.card))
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

/** The app's chosen language as [Strings] (widgets are drawn outside the activity, so the locale is applied by hand). */
@Composable
internal fun strs(): io.github.jarvis.companion.data.Strings {
    val c = io.github.jarvis.companion.ui.AppLocale.wrap(LocalContext.current)
    return io.github.jarvis.companion.data.Strings { id, a -> c.getString(id, *a) }
}

/** A string in the app's chosen language. */
@Composable
internal fun L(id: Int, vararg args: Any): String = io.github.jarvis.companion.ui.AppLocale.wrap(LocalContext.current).getString(id, *args)

@Composable
private fun Hint(text: String) = Text(text, style = Glass.t(Glass.muted), maxLines = 2)

/** How old a feed is, once it is too old to pass as current; null while fresh. */
@Composable
internal fun asOf(feed: String): String? {
    val store = WidgetStore.get(LocalContext.current)
    return WidgetFormat.asOf(store.feedAt(feed), System.currentTimeMillis(), store.error != null, strs())
}

/** [asOf] as a small line of its own. */
@Composable
internal fun AsOf(feed: String) {
    asOf(feed)?.let { Text(it, style = Glass.t(Glass.muted, 11), maxLines = 1) }
}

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
                off -> Hint(L(R.string.w_agents_off))
                s == null -> Hint(L(R.string.w_load_agents))
                else -> Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(GlanceModifier.defaultWeight()) {
                        Text(AgentsLogic.line(s, strs()), style = Glass.t(Glass.text, 14, bold = true), maxLines = 1)
                        listOfNotNull(AgentsLogic.more(s, strs()), asOf(WidgetStore.FEED_JOBS)).joinToString(" · ").takeIf { it.isNotEmpty() }?.let { Text(it, style = Glass.t(Glass.muted, 11), maxLines = 1) }
                    }
                    AgentsLogic.chip(s, strs())?.let { Chip(it, "warn") }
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
                off -> Hint(L(R.string.w_messages_off))
                !parsed -> Hint(L(R.string.w_load_messages))
                m == null -> Hint(L(R.string.w_no_messages))
                else -> Column(GlanceModifier.fillMaxWidth()) {
                    Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text(m.person, modifier = GlanceModifier.defaultWeight(), style = Glass.t(Glass.text, 14, bold = true), maxLines = 1)
                        if (m.unread) Chip(L(R.string.badge_new))
                    }
                    // message text only when the owner allowed it: a home screen is easily read by others
                    val line = if (WidgetPrivacy.showText(ctx)) MessageLogic.snippet(m.text) else L(if (m.unread) R.string.w_new_message else R.string.w_last_message)
                    Text(listOfNotNull(line, asOf(WidgetStore.FEED_MESSAGE)).joinToString(" · "), style = Glass.t(Glass.muted, 12), maxLines = 1)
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
                off -> Hint(L(R.string.w_parking_off))
                raw == null -> Hint(L(R.string.w_load))
                spot == null -> Hint(L(R.string.w_no_parking))
                else -> Column(GlanceModifier.fillMaxWidth()) {
                    Text(ParkingLogic.title(spot, System.currentTimeMillis(), strs()), style = Glass.t(Glass.text, 13, bold = true), maxLines = 1)
                    Text(ParkingLogic.detail(spot, strs()), style = Glass.t(Glass.muted, 11), maxLines = 1)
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
                Text(L(R.string.w_matters), style = Glass.mono(Glass.accent, 12), maxLines = 1)
                AsOf(WidgetStore.FEED_BRIEFING)
                Spacer(GlanceModifier.height(4.dp))
                when {
                    off -> Hint(L(R.string.w_briefing_off))
                    b == null -> Hint(L(R.string.w_load_briefing))
                    b.items.isEmpty() -> Text(BriefingLogic.empty(b, strs()), style = Glass.t(Glass.muted, 14))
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
                off -> Hint(L(R.string.w_home_off))
                home == null -> Hint(L(R.string.w_load_rooms))
                else -> {
                    val rows = RoomsLogic.rows(home)
                    if (rows.isEmpty()) Hint(L(R.string.w_no_rooms))
                    rows.take(slots).forEach { r ->
                        Row(GlanceModifier.fillMaxWidth().height(RoomsLogic.ROW_DP.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(RoomsLogic.icon(r), modifier = GlanceModifier.width(26.dp), style = Glass.t(Glass.text, 15))
                            Text(r.name, modifier = GlanceModifier.defaultWeight(), style = Glass.t(Glass.text, 13, bold = true), maxLines = 1)
                            Text(RoomsLogic.value(r, strs()), modifier = GlanceModifier.padding(end = 8.dp), style = Glass.mono(if (r.on) Glass.accent else Glass.muted, 12), maxLines = 1)
                            val state = RoomsLogic.pill(r, strs())
                            // the pill stays small, the area that reacts is the whole row height
                            Box(
                                GlanceModifier.width(56.dp).fillMaxHeight().clickable(
                                    actionRunCallback<RoomToggleAction>(
                                        actionParametersOf(ROOM_ID to r.id, ROOM_KIND to r.kind, ROOM_ON to r.on),
                                    ),
                                ).semantics { contentDescription = "${r.name}: $state" },
                                contentAlignment = Alignment.Center,
                            ) { Chip(state, if (r.on) "accent" else "off") }
                        }
                    }
                    val more = if (rows.size > slots) L(R.string.w_more, rows.size - slots) else null
                    listOfNotNull(more, asOf(WidgetStore.FEED_HOME)).joinToString(" · ").takeIf { it.isNotEmpty() }
                        ?.let { Text(it, style = Glass.t(Glass.muted, 11), maxLines = 1) }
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

// ---- Learn (4x2): streak, cards due, the next due words; a tap starts a 5-minute session ----

class LearnWidget : FeedWidget() {
    @Composable
    override fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val (raw, off) = feedModel(ctx, WidgetStore.FEED_LEARN)
        val t = raw?.let { runCatching { LearnWidgetLogic.parse(it) }.getOrNull() }
        val session = actionStartActivity(goToTab(ctx, "learn_session"))
        GlassCard(GlanceModifier.clickable(session)) {
            when {
                off -> Hint(L(R.string.w_learn_off))
                t == null -> Hint(L(R.string.w_load))
                else -> Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(GlanceModifier.defaultWeight()) {
                        Text(LearnWidgetLogic.title(t), style = Glass.t(Glass.text, 14, bold = true), maxLines = 1)
                        Text(
                            when {
                                t.due > 0 -> L(R.string.w_learn_due, t.due, LearnLogic.goalPct(t))
                                LearnLogic.goalPct(t) >= 100 -> L(R.string.w_learn_goal_reached)
                                else -> L(R.string.w_learn_goal_today, LearnLogic.goalLabel(t, strs()))
                            },
                            style = Glass.t(Glass.muted, 11), maxLines = 1,
                        )
                        val words = LearnWidgetLogic.wordsLine(t)
                        AsOf(WidgetStore.FEED_LEARN)
                        if (words.isNotEmpty()) Text(words, style = Glass.t(Glass.accent, 12), maxLines = 1)
                    }
                    Chip(L(R.string.w_learn_start), modifier = GlanceModifier.clickable(session))
                }
            }
        }
    }
}

class LearnReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = LearnWidget()
}

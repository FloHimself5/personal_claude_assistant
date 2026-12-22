package io.github.jarvis.companion.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.GlanceTheme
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
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.semantics.contentDescription
import androidx.glance.semantics.semantics
import androidx.glance.text.Text
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.Appearance
import io.github.jarvis.companion.ui.OrbState
import io.github.jarvis.companion.ui.orbBitmap

private val PAGE_DELTA = androidx.glance.action.ActionParameters.Key<Int>("delta")
private val PAGE_MAX = androidx.glance.action.ActionParameters.Key<Int>("max")

/** Opens the Talk overlay (never the app). */
internal fun talk(ctx: Context, mode: TalkMode): Action = actionStartActivity(TalkActivity.intent(ctx, mode))

/** The app's own orb in the state of the running question, drawn once for this size. */
@Composable
internal fun OrbImage(state: OrbState, side: Dp, modifier: GlanceModifier = GlanceModifier) {
    val px = (side.value * LocalContext.current.resources.displayMetrics.density).toInt().coerceIn(48, MAX_ORB_PX)
    val hue = Appearance.accent.hue
    val dark = Appearance.dark
    val bmp = remember(state, px, hue, dark) { orbBitmap(state, hue, dark, px) }
    Image(ImageProvider(bmp), L(R.string.w_talk), modifier.size(side))
}

/** Orb only, as large as the widget allows; the whole area is the button. */
@Composable
private fun OrbOnly(face: TalkFace) {
    val ctx = LocalContext.current
    val size = LocalSize.current
    Box(GlanceModifier.fillMaxSize().clickable(talk(ctx, face.mode)), contentAlignment = Alignment.Center) {
        OrbImage(face.orb, minOf(size.width, size.height))
    }
}

/** Small "Talk to Jarvis" widget: just the orb. A tap opens the overlay and it listens. */
class TalkOrbWidget : GlanceAppWidget() {
    override val sizeMode: SizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent {
            GlanceTheme {
                currentState(STAMP)
                val ctx = LocalContext.current
                OrbOnly(TalkFace.of(AskStore.load(ctx), showText = false, strs()))
            }
        }
    }
}

class TalkOrbReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TalkOrbWidget()
}

/**
 * Wide "Talk to Jarvis" widget: the orb (and the mic) listen, the text line types, both in the overlay over the home
 * screen. Below the line: the next appointment, or the last answer when the owner allowed message text on widgets.
 */
class AskWidget : GlanceAppWidget() {
    override val sizeMode: SizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { AskBar() } }
    }

    @Composable
    private fun AskBar() {
        currentState(STAMP) // subscribe: AskStore bumps it on every step
        val ctx = LocalContext.current
        val size = LocalSize.current
        val st = AskStore.load(ctx)
        val face = TalkFace.of(st, WidgetPrivacy.showText(ctx), strs())
        if (size.width < BAR_DP.dp) return OrbOnly(face)
        val voice = talk(ctx, face.mode)
        val type = talk(ctx, if (face.mode == TalkMode.SHOW) TalkMode.SHOW else TalkMode.TYPE)
        val bg = GlanceModifier.fillMaxSize().padding(horizontal = 6.dp, vertical = 4.dp).background(ImageProvider(Glass.pill))
        if (face.answer != null && size.height >= SCROLL_DP.dp) return AnswerTall(bg, st, actionStartActivity(goToTab(ctx, "jarvis")), voice, size.width, size.height)
        val below = face.answer ?: TalkFace.nextLine(WidgetStore.get(ctx).data()?.nextUp, strs()).takeIf { size.height >= TWO_LINES_DP.dp }
        val calm = st.phase != AskPhase.ERROR && st.choice?.blocking != true
        Row(bg, verticalAlignment = Alignment.CenterVertically) {
            Box(GlanceModifier.size(TOUCH_DP.dp).clickable(voice), contentAlignment = Alignment.Center) { OrbImage(face.orb, TOUCH_DP.dp) }
            Column(GlanceModifier.defaultWeight().fillMaxHeight().padding(start = 6.dp).clickable(type), verticalAlignment = Alignment.CenterVertically) {
                Text(face.line, style = Glass.t(if (calm) Glass.muted else Glass.warn, if (calm) 16 else 14), maxLines = if (below == null) 2 else 1)
                below?.let { Text(it, style = Glass.t(Glass.text, 13), maxLines = if (size.height >= SCROLL_DP.dp) 2 else 1) }
            }
            MicButton(voice)
        }
    }

    @Composable
    private fun MicButton(onMic: Action) {
        Image(
            ImageProvider(R.drawable.ic_mic), L(R.string.w_talk),
            GlanceModifier.size(TOUCH_DP.dp).padding(12.dp).clickable(onMic), colorFilter = ColorFilter.tint(Glass.accent),
        )
    }

    @Composable
    private fun AnswerTall(bg: GlanceModifier, st: AskState, onChat: Action, onMic: Action, width: Dp, height: Dp) {
        val ctx = LocalContext.current
        val compact = height < TALL_DP.dp * 1.5f
        val fontSp = if (compact) 12 else 14
        val perPage = AskPaging.charsPerPage(width.value, height.value, fontSp)
        val pages = AskPaging.paginate(st.answer, perPage)
        val page = AskPaging.clamp(AskStore.page(ctx, st.answer), pages.size)
        val tip = compact && !AskStore.tipDismissed(ctx) && page == pages.size - 1
        fun turn(d: Int) = actionRunCallback<AskPageAction>(actionParametersOf(PAGE_DELTA to d, PAGE_MAX to pages.size - 1))
        Column(bg.padding(horizontal = 8.dp, vertical = 4.dp)) {
            LazyColumn(GlanceModifier.fillMaxWidth().defaultWeight()) {
                if (st.transcript.isNotBlank() && page == 0) item { Text(L(R.string.w_you, st.transcript), style = Glass.t(Glass.muted, 11), maxLines = 1) }
                items(AskText.paragraphs(pages[page])) { p -> Text(p, style = Glass.t(Glass.text, fontSp), modifier = GlanceModifier.padding(bottom = if (compact) 1.dp else 4.dp)) }
                if (tip) item {
                    Text(L(R.string.w_tip_taller), style = Glass.t(Glass.muted, 11), modifier = GlanceModifier.clickable(actionRunCallback<AskTipAction>()))
                }
            }
            Row(GlanceModifier.fillMaxWidth().height(TOUCH_DP.dp), verticalAlignment = Alignment.CenterVertically) {
                if (pages.size > 1) {
                    PageButton("‹", L(R.string.talk_page_back), page > 0, turn(-1))
                    Text("${page + 1}/${pages.size}", style = Glass.mono(Glass.muted, 12))
                    PageButton("›", L(R.string.talk_page_next), page < pages.size - 1, turn(1))
                }
                Box(GlanceModifier.defaultWeight().fillMaxHeight().padding(start = 8.dp).clickable(onChat), contentAlignment = Alignment.CenterStart) {
                    Text(L(R.string.w_open_chat), style = Glass.mono(Glass.accent, 12), maxLines = 1)
                }
                MicButton(onMic)
            }
        }
    }

    @Composable
    private fun PageButton(sign: String, label: String, on: Boolean, action: Action) {
        Box(
            GlanceModifier.size(TOUCH_DP.dp).clickable(action).semantics { contentDescription = label },
            contentAlignment = Alignment.Center,
        ) { Text(sign, style = Glass.mono(if (on) Glass.accent else Glass.muted, 18)) }
    }

    private companion object {
        const val TALL_DP = 90

        /** From here on a long answer scrolls and pages inside the widget. */
        const val SCROLL_DP = 110

        const val TWO_LINES_DP = 64

        /** Narrower than this there is no room for text: only the orb. */
        const val BAR_DP = 150
    }
}

private const val TOUCH_DP = 48
private const val MAX_ORB_PX = 360

/** Page-turn tap (no app open): moves the stored page within bounds and redraws. */
class AskPageAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val st = AskStore.load(context)
        val max = parameters[PAGE_MAX] ?: 0
        AskStore.setPage(context, st.answer, AskPaging.turn(AskStore.page(context, st.answer), parameters[PAGE_DELTA] ?: 0, max + 1))
        AskStore.redraw(context)
    }
}

class AskTipAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        AskStore.dismissTip(context)
        AskStore.redraw(context)
    }
}

/** Paging math: how much answer text fits a widget size, and the chunks. */
object AskPaging {
    /** Approximate characters per page: width/(0.52 em) per line x height/(1.3 em) lines, minus chrome (48 dp of controls, transcript, padding). */
    fun charsPerPage(widthDp: Float, heightDp: Float, fontSp: Int): Int {
        val perLine = ((widthDp - 20f) / (fontSp * 0.52f)).toInt().coerceAtLeast(10)
        val lines = ((heightDp - 8f - 48f - 16f) / (fontSp * 1.3f)).toInt().coerceAtLeast(1)
        return perLine * lines
    }

    /** Splits [text] into chunks of at most [perPage] chars, breaking at paragraph/sentence/word boundaries. */
    fun paginate(text: String, perPage: Int): List<String> {
        val limit = perPage.coerceAtLeast(10)
        val out = mutableListOf<String>()
        var rest = text.trim()
        while (rest.length > limit) {
            val win = rest.substring(0, limit + 1)
            var cut = maxOf(win.lastIndexOf("\n\n"), win.lastIndexOf(". "), win.lastIndexOf("! "), win.lastIndexOf("? ")).let { if (it >= limit / 3) it + 1 else -1 }
            if (cut < 0) cut = win.lastIndexOf(' ').let { if (it > 0) it else limit }
            out += rest.substring(0, cut).trim()
            rest = rest.substring(cut).trim()
        }
        if (rest.isNotEmpty() || out.isEmpty()) out += rest
        return out
    }

    fun clamp(page: Int, count: Int) = page.coerceIn(0, (count - 1).coerceAtLeast(0))

    fun turn(page: Int, delta: Int, count: Int) = clamp(page + delta, count)
}

/** Splits an answer into scrollable blocks (LazyColumn items). */
object AskText {
    fun paragraphs(text: String): List<String> =
        text.split(Regex("\n\\s*\n|\n")).map { it.trim() }.filter { it.isNotEmpty() }.ifEmpty { listOf(text) }

    /** The transcript inside the server's voice-memo echo (`🎙️ "…"`, an assistant message), null for anything else. */
    fun echo(text: String): String? = ECHO.matchEntire(text.trim())?.groupValues?.get(1)?.trim()?.ifEmpty { null }

    private val ECHO = Regex("^\uD83C\uDF99\uFE0F?\\s*\"(.*)\"$", RegexOption.DOT_MATCHES_ALL)
}

class AskReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = AskWidget()
}

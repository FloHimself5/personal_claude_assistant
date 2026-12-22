package io.github.jarvis.companion.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.ContentScale
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.semantics.contentDescription
import androidx.glance.semantics.semantics
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.compose.ui.unit.sp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.AppLocale
import io.github.jarvis.companion.ui.OPEN_PREFIX
import io.github.jarvis.companion.ui.OrbState
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.front.TileFace

/**
 * "Jarvis board" (4x4, grows and shrinks): the front page on the home screen. The orb and his line open the talk sheet,
 * a tile opens its section. What it says comes from [BoardData].
 */
class BoardWidget : GlanceAppWidget() {
    override val sizeMode: SizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { Board() } }
    }

    @Composable
    private fun Board() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val size = LocalSize.current
        val tiles = BoardData.tiles(ctx, BoardData.status(ctx))
        val plan = BoardLogic.plan(size.width.value.toInt(), size.height.value.toInt(), ctx.resources.configuration.fontScale, tiles)
        val face = BoardData.face(ctx, plan.rows.flatten(), strs())
        Column(
            GlanceModifier.fillMaxSize().background(ImageProvider(Glass.card)).padding(BoardLogic.PAD.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Head(face, plan, if (plan.rows.isEmpty()) GlanceModifier.defaultWeight() else GlanceModifier)
            plan.rows.forEach { row ->
                Spacer(GlanceModifier.height(BoardLogic.GAP.dp))
                Row(GlanceModifier.fillMaxWidth().defaultWeight()) {
                    row.forEachIndexed { i, id ->
                        if (i > 0) Spacer(GlanceModifier.width(BoardLogic.GAP.dp))
                        Tile(id, face.tiles[id] ?: TileFace(), plan.sub, wide = row.size == 1, GlanceModifier.defaultWeight().fillMaxHeight())
                    }
                }
            }
        }
    }

    @Composable
    private fun Head(face: BoardFace, plan: BoardPlan, modifier: GlanceModifier) {
        val ctx = LocalContext.current
        val talk = TalkFace.of(AskStore.load(ctx), showText = false, strs())
        val asks = face.questions > 0
        Row(modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Box(GlanceModifier.size(plan.orbDp.dp).clickable(talk(ctx, talk.mode)), contentAlignment = Alignment.Center) {
                OrbImage(if (asks && talk.orb == OrbState.IDLE) OrbState.NEEDS_YOU else talk.orb, plan.orbDp.dp)
            }
            // his sentence: a question opens with its buttons, everything else is answered by writing back
            Box(
                GlanceModifier.defaultWeight().height(maxOf(plan.orbDp, 48).dp).padding(start = 10.dp, end = 4.dp).clickable(talk(ctx, if (asks) TalkMode.QUESTION else TalkMode.TYPE)),
                contentAlignment = Alignment.CenterStart,
            ) { Text(face.line, style = Glass.t(if (asks) Glass.warn else Glass.text, 15), maxLines = plan.lines) }
        }
    }

    /** One tile in the kiosk's look: an edge, a raised surface, name, figure and a small line; one stop for TalkBack. */
    @Composable
    private fun Tile(id: String, face: TileFace, sub: Boolean, wide: Boolean, modifier: GlanceModifier) {
        val ctx = LocalContext.current
        val title = Sections.titleRes(id)?.let { L(it) } ?: id
        val spoken = (listOf(title) + listOfNotNull(face.big, face.sub).joinToString(" ") + if (wide) face.lines else emptyList())
            .filter { it.isNotBlank() }.joinToString(", ")
        val open = actionStartActivity(goToTab(ctx, OPEN_PREFIX + id))
        Box(
            modifier.background(ImageProvider(R.drawable.bg_tile), ContentScale.FillBounds, ColorFilter.tint(if (face.lit) Glass.accent else Glass.tileEdge)).padding(1.5.dp)
                .clickable(open).semantics { contentDescription = spoken },
        ) {
            Row(
                GlanceModifier.fillMaxSize().background(ImageProvider(R.drawable.bg_tile_inner), ContentScale.FillBounds, ColorFilter.tint(Glass.tile)).padding(horizontal = 11.dp, vertical = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(GlanceModifier.defaultWeight()) {
                    Text(title.uppercase(AppLocale.wrap(ctx).resources.configuration.locales[0]), style = TextStyle(Glass.muted, 11.sp, FontWeight.Bold), maxLines = 1)
                    face.big?.let { Text(it, style = TextStyle(Glass.text, 20.sp, FontWeight.Bold), maxLines = 1) }
                    if (face.sub != null && (sub || face.big == null)) Text(face.sub, style = Glass.t(Glass.muted, 12), maxLines = if (face.big == null) 2 else 1)
                }
                if (wide && face.lines.isNotEmpty()) {
                    Column(GlanceModifier.defaultWeight().padding(start = 10.dp)) { face.lines.forEach { Text(it, style = Glass.t(Glass.text, 13), maxLines = 1) } }
                }
            }
        }
    }
}

class BoardReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = BoardWidget()
}

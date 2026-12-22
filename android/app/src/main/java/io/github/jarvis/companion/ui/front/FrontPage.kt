package io.github.jarvis.companion.ui.front

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.text.TextAutoSize
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.isTraversalGroup
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.traversalIndex
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.LineHeightStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.AppViewModel
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.OrbState
import java.time.LocalDateTime
import java.time.format.TextStyle as DayStyle
import kotlinx.coroutines.delay

/** The kiosk's page: a soft glow at the top over the page colour. */
fun Modifier.frontBackground(): Modifier = background(Front.Page).drawBehind {
    val r = size.width * 1.2f
    drawRect(
        Brush.radialGradient(0f to Front.Glow, .72f to Front.Glow.copy(alpha = 0f), center = Offset(size.width / 2, 0f), radius = maxOf(r, size.height * .6f)),
        size = Size(size.width, size.height),
    )
}

/** Text of the front page: the app's body face with tight, even lines. */
internal fun frontText(size: Float, weight: FontWeight = FontWeight.Medium, line: Float = 1.3f) = TextStyle(
    fontFamily = Jarvis.Body, fontWeight = weight, fontSize = size.sp, lineHeight = (size * line).sp,
    lineHeightStyle = LineHeightStyle(LineHeightStyle.Alignment.Center, LineHeightStyle.Trim.None),
)

/** Text on one line gets a little smaller before it is cut; when the page scrolls it wraps instead. */
internal fun shrink(style: TextStyle, plan: FrontPlan): TextAutoSize? =
    if (plan.scroll) null else TextAutoSize.StepBased(minFontSize = style.fontSize * .8f, maxFontSize = style.fontSize, stepSize = .5.sp)

/** The current time, renewed every few seconds (the header shows minutes). */
@Composable
internal fun rememberMinute(): LocalDateTime {
    var now by remember { mutableStateOf(LocalDateTime.now().withSecond(0).withNano(0)) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(5_000)
            now = LocalDateTime.now().withSecond(0).withNano(0)
        }
    }
    return now
}

/**
 * The start screen: time and weather, the orb with his line, the tiles. Tiles share the height, so it never scrolls at
 * normal font sizes ([FrontLayout]). [say]: his sentence or answer; [onSay] what a tap on it does.
 */
@Composable
internal fun FrontPage(
    vm: AppViewModel,
    talk: JarvisTalk,
    board: TileBoard,
    weather: String?,
    say: String,
    sayLabel: String,
    onSay: () -> Unit,
    onOpen: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    BoxWithConstraints(modifier.fillMaxSize().semantics { isTraversalGroup = true }) {
        val font = LocalDensity.current.fontScale
        val rows = FrontLayout.rows(board.tiles, font)
        val plan = remember(maxHeight, font, rows.size) { FrontLayout.plan(maxHeight.value.toInt(), font, rows.size) }
        val body = Modifier.fillMaxSize()
            .then(if (plan.scroll) Modifier.verticalScroll(rememberScrollState()) else Modifier)
            .padding(start = 16.dp, end = 16.dp, top = FrontLayout.PAD_TOP.dp, bottom = FrontLayout.PAD_BOTTOM.dp)
        Column(body) {
            Header(board, weather, onOpen)
            Stage(vm, talk, board, plan, say, sayLabel, onSay)
            TileGrid(board, plan, onOpen, if (plan.scroll) Modifier.fillMaxWidth() else Modifier.fillMaxWidth().weight(1f))
        }
    }
}

@Composable
private fun Header(board: TileBoard, weather: String?, onOpen: (String) -> Unit) {
    val now = rememberMinute()
    val locale = LocalConfiguration.current.locales[0]
    val settings = stringResource(R.string.page_settings)
    val day = now.dayOfWeek.getDisplayName(DayStyle.FULL_STANDALONE, locale)
    // a long weekday next to a long forecast: the short name keeps the forecast readable
    var short by remember(weather, day) { mutableStateOf(false) }
    val name = if (short) now.dayOfWeek.getDisplayName(DayStyle.SHORT_STANDALONE, locale) else day
    Row(Modifier.fillMaxWidth().heightIn(min = FrontLayout.HEADER.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(FrontTiles.hm(now.toLocalTime()), style = frontText(26f, FontWeight.SemiBold).copy(fontFeatureSettings = "tnum"), color = Front.Text, maxLines = 1)
        Text(
            listOfNotNull(name, weather).joinToString(" · "), Modifier.weight(1f), style = frontText(16f), color = Front.Muted,
            maxLines = 1, overflow = TextOverflow.Ellipsis, onTextLayout = { if (it.hasVisualOverflow && !short) short = true },
        )
        Box(
            Modifier.size(48.dp).onGloballyPositioned { board.bounds[MorePage.SETTINGS] = it.boundsInRoot() }.clip(RoundedCornerShape(16.dp)).background(Front.High)
                .border(2.dp, Front.Edge, RoundedCornerShape(16.dp)).clickable(role = Role.Button) { onOpen(MorePage.SETTINGS) }
                .semantics { contentDescription = settings },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Default.Settings, null, tint = Front.Muted) }
    }
}

/** The orb with its state and his line: stacked on tall screens, side by side on shorter ones. */
@Composable
private fun Stage(vm: AppViewModel, talk: JarvisTalk, board: TileBoard, plan: FrontPlan, say: String, sayLabel: String, onSay: () -> Unit) {
    val tall = plan.step == FrontStep.TALL
    if (tall) Column(Modifier.fillMaxWidth().semantics { isTraversalGroup = true }, horizontalAlignment = Alignment.CenterHorizontally) {
        // the canvas carries the glow, so it reaches into its neighbours like in the kiosk
        Box(Modifier.size(plan.orb.dp, (plan.orb - 34).dp)) { TalkOrb(vm, talk, plan.orb.dp, Modifier.requiredSize(plan.orb.dp).offset(y = 3.dp)) }
        Status(talk, plan, Modifier.padding(bottom = 10.dp))
        Line(talk, board, plan, say, sayLabel, onSay, Modifier.padding(start = 4.dp, end = 4.dp, bottom = 16.dp))
    } else Row(Modifier.fillMaxWidth().padding(bottom = 8.dp).semantics { isTraversalGroup = true }, verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size((plan.orb - 20).dp, (plan.orb - 24).dp)) { TalkOrb(vm, talk, plan.orb.dp, Modifier.requiredSize(plan.orb.dp).offset(x = (-4).dp)) }
        Column(Modifier.weight(1f).padding(start = 10.dp)) {
            Status(talk, plan, Modifier.padding(bottom = 4.dp))
            Line(talk, board, plan, say, sayLabel, onSay, Modifier)
        }
    }
}

@Composable
private fun Status(talk: JarvisTalk, plan: FrontPlan, modifier: Modifier) {
    val tall = plan.step == FrontStep.TALL
    val style = frontText(if (tall) 16f else 15f)
    val asking = talk.mode == OrbState.NEEDS_YOU
    val recording = talk.listening
    val text = orbStatus(talk)
    BasicText(
        if (asking) questionText(talk.questions.size) else text,
        modifier.semantics { traversalIndex = 1f }
            // the clock of a recording must not be read out every second
            .then(if (recording) Modifier else Modifier.semantics { liveRegion = LiveRegionMode.Polite })
            .then(if (asking) Modifier.clip(Jarvis.Pill).clickable(role = Role.Button) { talk.showCard() }.background(Jarvis.Warn.copy(alpha = .16f)).padding(horizontal = 12.dp) else Modifier),
        style = style.copy(
            textAlign = if (tall) TextAlign.Center else TextAlign.Start,
            color = when {
                talk.mode == OrbState.RECORDING || talk.mode == OrbState.CANCEL -> Jarvis.Error
                asking -> Jarvis.Warn
                else -> Front.Muted
            },
        ),
        maxLines = if (plan.scroll) 3 else 1, overflow = TextOverflow.Ellipsis, autoSize = shrink(style, plan),
    )
}

/** His sentence with the accent rule. While he listens: what the next tap does, and the two ways out. */
@Composable
private fun Line(talk: JarvisTalk, board: TileBoard, plan: FrontPlan, say: String, sayLabel: String, onSay: () -> Unit, modifier: Modifier) {
    val tall = plan.step == FrontStep.TALL
    val style = frontText(if (tall) 19f else 17f)
    val accent = Jarvis.Accent
    val rule = Modifier.drawBehind { drawRoundRect(accent, size = Size(4.dp.toPx(), size.height), cornerRadius = androidx.compose.ui.geometry.CornerRadius(2.dp.toPx())) }
    val height = with(LocalDensity.current) { (style.lineHeight * FrontLayout.minLines(plan.step)).toDp() }
    when {
        board.editing -> Row(modifier.fillMaxWidth().heightIn(min = height), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.front_edit_hint), Modifier.weight(1f), style = frontText(15f), color = Front.Text, maxLines = 3, overflow = TextOverflow.Ellipsis)
            FrontPill(stringResource(R.string.front_edit_done), strong = true) { board.editing = false }
        }
        talk.listening -> Row(modifier.fillMaxWidth().heightIn(min = height), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FrontPill(stringResource(R.string.front_talk_cancel), compact = !tall) { talk.cancel() }
            FrontPill(stringResource(R.string.front_talk_write), compact = !tall) { talk.write() }
            if (tall) Text(stringResource(R.string.front_orb_send_hint), Modifier.weight(1f), style = frontText(14f), color = Front.Muted, maxLines = 2)
        }
        else -> Box(
            modifier.fillMaxWidth().heightIn(min = height).semantics { traversalIndex = -1f }.clickable(onClickLabel = sayLabel, onClick = onSay),
            contentAlignment = Alignment.CenterStart,
        ) {
            Text(
                say, Modifier.then(rule).padding(start = 16.dp).semantics { liveRegion = LiveRegionMode.Polite }, style = style, color = Front.Text,
                maxLines = if (plan.scroll) 12 else plan.sayLines, overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

/** A button of the front page's look, 48 dp to touch. */
@Composable
internal fun FrontPill(text: String, modifier: Modifier = Modifier, strong: Boolean = false, compact: Boolean = false, onClick: () -> Unit) {
    Box(
        modifier.heightIn(min = 48.dp).clip(RoundedCornerShape(16.dp)).background(if (strong) Jarvis.Accent else Front.High)
            .border(2.dp, if (strong) Color.Transparent else Front.Edge, RoundedCornerShape(16.dp)).clickable(role = Role.Button, onClick = onClick).padding(horizontal = if (compact) 8.dp else 16.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, style = frontText(if (compact) 13f else 15f, FontWeight.SemiBold), color = if (strong) Jarvis.OnAccent else Front.Text, maxLines = 1) }
}

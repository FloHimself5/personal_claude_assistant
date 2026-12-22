package io.github.jarvis.companion.ui.front

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.text.TextAutoSize
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.zIndex
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.ClearListItem
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.LocalReducedMotion
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections

/** The tiles on screen and their arranging mode. [bounds]: where each tile lies (a section grows out of its tile). */
@Stable
class TileBoard {
    var tiles by mutableStateOf(emptyList<String>())
    var faces by mutableStateOf(emptyMap<String, TileFace>())
    /** Sections that could still become a tile. */
    var spare by mutableStateOf(emptyList<String>())
    var editing by mutableStateOf(false)
    val bounds = HashMap<String, Rect>()

    fun save(edited: List<String>) = FrontStore.save(tiles, edited)
}

@Composable
internal fun tileTitle(id: String): String = when (id) {
    Sections.MORE -> stringResource(R.string.front_more)
    else -> Sections.titleRes(id)?.let { stringResource(it) } ?: id
}

/** The tiles in rows that share the height by weight (or take what they need when the page scrolls), the fixed last row below. */
@Composable
internal fun TileGrid(board: TileBoard, plan: FrontPlan, onOpen: (String) -> Unit, modifier: Modifier) {
    var change by remember { mutableStateOf<String?>(null) }
    val font = LocalDensity.current.fontScale
    val rows = FrontLayout.rows(board.tiles, font)
    val last = if (font >= FrontLayout.ONE_COLUMN_FONT) listOf(1, 1) else listOf(2)
    val addLabel = stringResource(R.string.front_edit_add)
    val canAdd = board.editing && board.tiles.size < FrontLayout.MAX_TILES && board.spare.isNotEmpty()
    Layout(
        modifier = modifier,
        content = {
            board.tiles.forEachIndexed { i, id ->
                key(id) { DataTile(id, board, plan, wide = rows.any { it.wide && it.tiles[0] == id }, index = i, onOpen = onOpen, onChange = { change = id }) }
            }
            key(Sections.JARVIS) {
                TileBox(Sections.JARVIS, board, plan, TileTap { onOpen(Sections.JARVIS) }, tileTitle(Sections.JARVIS) + ", " + stringResource(R.string.front_chat_sub)) {
                    TileLabel(tileTitle(Sections.JARVIS), plan)
                    val style = frontText(if (plan.step == FrontStep.TINY) 15f else 16.5f).copy(color = Front.Text)
                    BasicText(stringResource(R.string.front_chat_sub), style = style, maxLines = if (plan.scroll) 2 else 1, overflow = TextOverflow.Ellipsis, autoSize = shrink(style, plan))
                }
            }
            key(Sections.MORE) {
                val label = if (canAdd) addLabel else tileTitle(Sections.MORE)
                TileBox(Sections.MORE, board, plan, TileTap { if (canAdd) change = "" else onOpen(Sections.MORE) }, label) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text(label, Modifier.weight(1f), style = frontText(if (plan.step == FrontStep.TINY) 15f else 16.5f), color = Front.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        if (!canAdd) NineDots()
                    }
                }
            }
        },
    ) { measurables, constraints ->
        val gap = FrontLayout.GAP.dp.roundToPx()
        val w = constraints.maxWidth
        val half = (w - gap) / 2
        val sizes = rows.map { it.tiles.size } + last
        val weights = rows.indices.map { if (it == 0) FrontLayout.W_FIRST else FrontLayout.W_ROW } + last.map { FrontLayout.W_LAST }
        val fixed = constraints.hasFixedHeight && !plan.scroll
        val free = if (fixed) constraints.maxHeight - gap * (sizes.size - 1) else 0
        var next = 0
        val placeables = sizes.mapIndexed { r, n ->
            val row = measurables.subList(next, next + n)
            next += n
            val width = if (n == 1) w else half
            val h = if (fixed) (free * weights[r] / weights.sum()).toInt()
            else maxOf((plan.rowDp * weights[r]).dp.roundToPx(), row.maxOf { it.minIntrinsicHeight(width) })
            row.map { it.measure(Constraints.fixed(width, h)) }
        }
        val height = placeables.sumOf { it[0].height } + gap * (sizes.size - 1)
        layout(w, if (fixed) constraints.maxHeight else height) {
            var y = 0
            placeables.forEach { row ->
                row.forEachIndexed { c, p -> p.placeRelative(c * (half + gap), y) }
                y += row[0].height + gap
            }
        }
    }
    change?.let { id -> TileDialog(id.ifEmpty { null }, board) { change = null } }
}

@Composable
private fun DataTile(id: String, board: TileBoard, plan: FrontPlan, wide: Boolean, index: Int, onOpen: (String) -> Unit, onChange: () -> Unit) {
    val face = board.faces[id] ?: TileFace()
    val title = tileTitle(id)
    val tiny = plan.step == FrontStep.TINY
    val spoken = (listOf(title) + listOfNotNull(face.big, face.sub).joinToString(" ") + if (wide) face.lines else emptyList()).filter { it.isNotBlank() }.joinToString(", ")
    val up = stringResource(R.string.front_edit_up)
    val down = stringResource(R.string.front_edit_down)
    val edit = stringResource(R.string.front_edit_start)
    var drag by remember { mutableStateOf<Offset?>(null) } // the finger, in root coordinates
    var grab by remember { mutableStateOf(Offset.Zero) } // where in the tile it took hold
    val boardNow by rememberUpdatedState(board)
    val actions = buildList {
        if (index > 0) add(CustomAccessibilityAction(up) { board.save(TileChoice.moveBy(board.tiles, id, -1)); true })
        if (index < board.tiles.lastIndex) add(CustomAccessibilityAction(down) { board.save(TileChoice.moveBy(board.tiles, id, 1)); true })
        add(CustomAccessibilityAction(edit) { board.editing = true; true })
    }
    val tap = TileTap(
        label = stringResource(if (board.editing) R.string.front_edit_change else R.string.front_open_cd),
        onLong = { board.editing = true },
    ) { if (board.editing) onChange() else onOpen(id) }
    val dragging = Modifier.pointerInput(id) {
        // the same press that starts arranging already carries the tile (like the kiosk)
        detectDragGesturesAfterLongPress(
            onDragStart = { at ->
                boardNow.editing = true
                grab = at
                drag = boardNow.bounds[id]?.topLeft?.plus(at)
            },
            onDragEnd = { drag = null },
            onDragCancel = { drag = null },
        ) { change, amount ->
            change.consume()
            val at = drag?.plus(amount) ?: return@detectDragGesturesAfterLongPress
            drag = at
            val over = boardNow.tiles.firstOrNull { boardNow.bounds[it]?.contains(at) == true }
            if (over != null && over != id) boardNow.save(TileChoice.move(boardNow.tiles, id, over))
        }
    }
    TileBox(id, board, plan, tap, spoken, dragging, lit = face.lit, actions = actions, lifted = drag?.minus(grab)) {
        TileLabel(title, plan)
        if (wide && face.lines.isNotEmpty()) Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(20.dp)) {
            Column(Modifier.weight(1f, fill = false), verticalArrangement = Arrangement.spacedBy(if (tiny) 0.dp else 3.dp)) { Figure(face, plan) }
            val edge = Front.Edge
            Column(
                Modifier.weight(1.35f).drawBehind { drawRect(edge, size = androidx.compose.ui.geometry.Size(2.dp.toPx(), size.height)) }.padding(start = 18.dp),
                verticalArrangement = Arrangement.spacedBy(3.dp),
            ) {
                face.lines.forEach { Text(it, style = frontText(if (tiny) 15f else 16.5f), color = Front.Text, maxLines = if (plan.scroll) 2 else 1, overflow = TextOverflow.Ellipsis) }
            }
        } else Figure(face, plan)
    }
}

@Composable
private fun Figure(face: TileFace, plan: FrontPlan) {
    val tiny = plan.step == FrontStep.TINY
    val size = if (tiny) 23f else 29f
    // the figure gets smaller before it is cut ("+1.026,76 €" on a narrow phone)
    if (face.big != null) BasicText(
        face.big, maxLines = 1, overflow = TextOverflow.Ellipsis,
        style = frontText(size, FontWeight.SemiBold, 1.1f).copy(color = Front.Text, fontFeatureSettings = "tnum"),
        autoSize = if (plan.scroll) null else TextAutoSize.StepBased(minFontSize = 15.sp, maxFontSize = size.sp, stepSize = 1.sp),
    )
    val small = frontText(if (tiny) 14f else 15f).copy(color = Front.Muted)
    if (face.sub != null && (plan.sub || face.big == null)) BasicText(
        face.sub, style = small, maxLines = if (plan.scroll) 3 else if (face.big == null) 2 else 1, overflow = TextOverflow.Ellipsis,
        autoSize = if (face.big == null || ", " in face.sub) null else shrink(small, plan), // a list of names is long anyway
    )
}

@Composable
private fun TileLabel(text: String, plan: FrontPlan) = Text(
    text.uppercase(LocalConfiguration.current.locales[0]), style = frontText(if (plan.step == FrontStep.TINY) 12f else 13f, FontWeight.SemiBold).copy(letterSpacing = .07.em),
    color = Front.Muted, maxLines = 1, overflow = TextOverflow.Ellipsis,
)

/** Tap and long press of a tile; the press itself is drawn by [TileBox] (the tile sinks a little, no ripple). */
private class TileTap(val label: String? = null, val onLong: (() -> Unit)? = null, val onClick: () -> Unit)

/** The tile's body: rounded, softly shaded, an accent edge when something is on; one stop for TalkBack. */
@Composable
private fun TileBox(
    id: String,
    board: TileBoard,
    plan: FrontPlan,
    tap: TileTap,
    spoken: String,
    dragging: Modifier = Modifier,
    lit: Boolean = false,
    actions: List<CustomAccessibilityAction> = emptyList(),
    lifted: Offset? = null,
    content: @Composable () -> Unit,
) {
    val source = remember { MutableInteractionSource() }
    val pressed by source.collectIsPressedAsState()
    val reduced = LocalReducedMotion.current
    val scale by animateFloatAsState(if (lifted != null) 1.04f else if (pressed) .97f else 1f, tween(140), label = "press")
    val arranging = board.editing && board.tiles.contains(id)
    val wiggle = if (arranging && !reduced && lifted == null) rememberInfiniteTransition(label = "wiggle").animateFloat(
        -.5f, .5f, infiniteRepeatable(tween(360), RepeatMode.Reverse), label = "wiggle",
    ).value * (if (board.tiles.indexOf(id) % 2 == 0) 1 else -1) else 0f
    val shape = RoundedCornerShape(24.dp)
    val edge = if (lit || lifted != null) Jarvis.Accent.copy(alpha = .75f) else Front.Edge
    val dash = Jarvis.Accent.copy(alpha = .6f)
    Column(
        Modifier
            .zIndex(if (lifted != null) 2f else 0f)
            .onGloballyPositioned { board.bounds[id] = it.boundsInRoot() }
            .graphicsLayer {
                scaleX = scale
                scaleY = scale
                rotationZ = wiggle
                if (lifted != null) board.bounds[id]?.let { translationX = lifted.x - it.left; translationY = lifted.y - it.top }
            }
            .clip(shape)
            .background(Brush.linearGradient(listOf(Front.High, Front.Low)), shape)
            .border(2.dp, edge, shape)
            .then(if (arranging && lifted == null) Modifier.drawBehind {
                val inset = 7.dp.toPx()
                drawRoundRect(
                    dash, Offset(inset, inset), androidx.compose.ui.geometry.Size(size.width - 2 * inset, size.height - 2 * inset), CornerRadius(17.dp.toPx()),
                    Stroke(2.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(6.dp.toPx(), 5.dp.toPx()))),
                )
            } else Modifier)
            .combinedClickable(source, null, onClickLabel = tap.label, role = Role.Button, onLongClick = tap.onLong, onClick = tap.onClick)
            .then(dragging)
            .semantics(mergeDescendants = true) {
                contentDescription = spoken
                if (actions.isNotEmpty()) customActions = actions
            }
            .fillMaxHeight()
            .padding(horizontal = 16.dp, vertical = if (plan.step == FrontStep.TINY) 3.dp else 6.dp),
        verticalArrangement = Arrangement.spacedBy(if (plan.step == FrontStep.TINY) 0.dp else 3.dp, Alignment.CenterVertically),
    ) { Column(Modifier.clearAndSetSemantics { }, verticalArrangement = Arrangement.spacedBy(if (plan.step == FrontStep.TINY) 0.dp else 3.dp)) { content() } }
}

@Composable
private fun NineDots() {
    val c = Jarvis.Accent
    Canvas(Modifier.size(28.dp)) {
        val r = size.width * 2.6f / 24
        for (x in 0..2) for (y in 0..2) drawCircle(c, r, Offset(size.width * (5 + 7 * x) / 24, size.width * (5 + 7 * y) / 24))
    }
}

/** What a tile shows and where it stands: move it, swap its section, remove it; [id] null adds a new tile. */
@Composable
private fun TileDialog(id: String?, board: TileBoard, onClose: () -> Unit) {
    fun apply(next: List<String>) { board.save(next); onClose() }
    AlertDialog(
        onDismissRequest = onClose,
        containerColor = Jarvis.Panel,
        title = { Text(if (id == null) stringResource(R.string.front_edit_add) else tileTitle(id)) },
        text = {
            Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                if (id != null) {
                    val i = board.tiles.indexOf(id)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (i > 0) FrontPill(stringResource(R.string.front_edit_up)) { apply(TileChoice.moveBy(board.tiles, id, -1)) }
                        if (i < board.tiles.lastIndex) FrontPill(stringResource(R.string.front_edit_down)) { apply(TileChoice.moveBy(board.tiles, id, 1)) }
                    }
                    if (board.tiles.size > 1) TextButton(onClick = { apply(TileChoice.remove(board.tiles, id)) }) { Text(stringResource(R.string.front_edit_remove), color = Jarvis.Error) }
                    if (board.spare.isNotEmpty()) Text(stringResource(R.string.front_edit_replace), Modifier.padding(top = 8.dp), style = frontText(14f), color = Front.Muted)
                }
                board.spare.forEach { other ->
                    ClearListItem(
                        { Text(tileTitle(other)) },
                        Modifier.clickable(role = Role.Button) { apply(if (id == null) TileChoice.add(board.tiles, other) else TileChoice.replace(board.tiles, id, other)) },
                    )
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text(stringResource(R.string.cancel)) } },
    )
}

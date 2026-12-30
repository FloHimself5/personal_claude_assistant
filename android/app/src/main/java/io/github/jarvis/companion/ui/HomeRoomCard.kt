package io.github.jarvis.companion.ui

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.GlideLogic
import io.github.jarvis.companion.data.GlowMap
import io.github.jarvis.companion.data.HomeRoom
import io.github.jarvis.companion.data.LampState
import io.github.jarvis.companion.data.RoomLogic
import kotlinx.coroutines.delay

private const val WATCH_MS = 10_000L

/** Opens the room with the page. While the page is in front ([watch]) a lamp switched elsewhere shows within seconds. */
@Composable
fun RoomLife(room: HomeRoomController, watch: Boolean) {
    DisposableEffect(room) {
        room.open()
        onDispose { room.close() }
    }
    val owner = LocalLifecycleOwner.current
    if (watch) LaunchedEffect(room, owner) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                room.look()
                delay(WATCH_MS)
            }
        }
    }
}

/** The room as a picture: the lit lamps shine in it, a tap on one switches it. Below, the same lamps as switches. */
@Composable
fun RoomCard(ctl: HomeRoomController, ui: RoomUi, home: HomeUi, plugs: PlugsUi?, lights: HomeController) {
    val room = ui.room ?: return
    val states = ctl.states(room, home, plugs)
    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (ui.rooms.size > 1) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    ui.rooms.forEach { r -> Pill(r.name, selected = r.id == room.id) { ctl.pick(r.id) } }
                }
            }
            // as high as its button from the start, so the picture does not move when the devices answer
            Row(Modifier.heightIn(min = 40.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(room.name, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (states.any { it.reachable && !it.critical }) {
                    Pill(stringResource(if (RoomLogic.anyOn(states)) R.string.ui_room_all_off else R.string.ui_room_all_on), strong = true) { ctl.all(room) }
                }
            }
            key(room.id) { RoomPicture(room, ui, states) { ctl.flip(room, it) } }
            if (!(home.stale && plugs?.stale != false)) MonoLabel(stringResource(R.string.ui_room_hint))
            val columns = RoomLogic.columns(room.lamps.size, LocalDensity.current.fontScale)
            room.lamps.indices.chunked(columns).forEach { row ->
                Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    row.forEach { i ->
                        val glides = glideName(states[i], home)
                        LampSwitch(room.lamps[i].name, states[i], glides, Modifier.weight(1f)) { ctl.flip(room, i) }
                    }
                    repeat(columns - row.size) { Spacer(Modifier.weight(1f)) }
                }
            }
            GlidePill(GlideLogic.of(room.name, states), home.home?.glides, lights)
        }
    }
}

@Composable
private fun RoomPicture(room: HomeRoom, ui: RoomUi, states: List<LampState>, onTap: (Int) -> Unit) {
    val art = ui.art
    val day = !Appearance.palette.dark && room.day != null // the dark look shows the room at dusk all day, like the kiosk
    val levels: List<State<Float>> = room.lamps.mapIndexed { i, lamp ->
        animateFloatAsState(RoomLogic.opacity(lamp.layer, states[i].level, day), tween(motionMs(500)), label = "lamp")
    }
    val label = stringResource(R.string.ui_room_picture, room.name)
    val tap by rememberUpdatedState(onTap)
    Box(
        Modifier.fillMaxWidth().aspectRatio(room.width.toFloat() / room.height).semantics { contentDescription = label }
            .pointerInput(art) {
                val glow = room.lamps.map { art?.get(it.layer.image)?.glow }
                detectTapGestures { at -> GlowMap.hit(glow, at.x / size.width, at.y / size.height)?.let { tap(it) } }
            },
        contentAlignment = Alignment.Center,
    ) {
        if (art == null) {
            Text(stringResource(if (ui.failed) R.string.ui_room_no_picture else R.string.ui_room_loading), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        } else {
            // a layer of its own: the light adds up on the picture, not on the card behind it
            Canvas(Modifier.fillMaxSize().graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }) {
                picture(art[if (day) room.day else room.dusk], 1f)
                room.always.forEach { picture(art[it.image], RoomLogic.opacity(it, 1f, day), BlendMode.Plus) }
                room.lamps.forEachIndexed { i, lamp -> picture(art[lamp.layer.image], levels[i].value, BlendMode.Plus) }
            }
        }
    }
}

private fun DrawScope.picture(art: RoomArt?, alpha: Float, blend: BlendMode = BlendMode.SrcOver) {
    val img = art?.image ?: return
    if (alpha <= 0f) return
    val to: Size = size
    drawImage(img, dstSize = IntSize(to.width.toInt(), to.height.toInt()), alpha = alpha.coerceAtMost(1f), blendMode = blend, filterQuality = FilterQuality.Medium)
}

/** "Colour glide: Ocean" while the lamp is in the mode. */
@Composable
private fun glideName(st: LampState, home: HomeUi): String? {
    val now = st.light?.glide?.takeIf { st.on } ?: return null
    val choices = home.home?.glides ?: return null
    return stringResource(R.string.ui_glide_now, choices.paletteName(now, LocalConfiguration.current.locales[0].language))
}

/** A lamp as a switch: amber when on, without a surface when its device does not answer. */
@Composable
private fun LampSwitch(name: String, st: LampState, glide: String?, modifier: Modifier, onFlip: () -> Unit) {
    val fill = when {
        !st.reachable -> Color.Transparent
        st.on -> Jarvis.On
        else -> Jarvis.step(LocalStep.current)
    }
    val sub = when {
        !st.reachable -> R.string.ui_plug_unreachable
        st.on -> R.string.ui_room_on
        else -> R.string.ui_room_off
    }
    Column(
        modifier.fillMaxHeight().heightIn(min = 64.dp).clip(Jarvis.Control).background(fill, Jarvis.Control)
            .toggleable(st.on, enabled = st.reachable, role = Role.Switch) { onFlip() }
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Text(name, style = MaterialTheme.typography.labelLarge, color = if (!st.reachable) Jarvis.TextMuted else if (st.on) Jarvis.OnOn else Jarvis.Text, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Text(glide ?: stringResource(sub), style = Jarvis.Label, color = if (st.on) Jarvis.OnOn else Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.GlideChoices
import io.github.jarvis.companion.data.GlideLogic
import io.github.jarvis.companion.data.HomeGroup
import io.github.jarvis.companion.data.HomeLight
import io.github.jarvis.companion.data.HomeLogic
import io.github.jarvis.companion.data.HomeModel
import io.github.jarvis.companion.data.Plug
import io.github.jarvis.companion.data.PlugModel
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.Slider
import io.github.jarvis.companion.ui.kit.Switch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeScreen(home: HomeController, plugs: PlugsController? = null, room: HomeRoomController? = null, modifier: Modifier = Modifier, onOpenConnections: () -> Unit = {}, onLeaving: (() -> Unit)? = null) {
    val ui by home.state.collectAsStateWithLifecycle()
    val plugsUi = plugs?.state?.collectAsStateWithLifecycle()?.value
    val roomUi = room?.state?.collectAsStateWithLifecycle()?.value
    LaunchedEffect(Unit) { home.refresh(force = false); plugs?.refresh() }
    var seen by remember { mutableStateOf(false) } // the pager builds this page beside its neighbours too
    if (room != null) RoomLife(room, watch = seen && !roomUi?.rooms.isNullOrEmpty())
    PullToRefreshBox(
        isRefreshing = ui.loading,
        onRefresh = { home.refresh(force = true); plugs?.refresh(); room?.load() },
        modifier = modifier.fillMaxSize().onGloballyPositioned { seen = !it.boundsInWindow().isEmpty },
    ) {
        plugsUi?.confirm?.let { name ->
            io.github.jarvis.companion.ui.kit.AlertDialog(
                onDismissRequest = { plugs?.dismissConfirm() },
                title = { Text(name) },
                text = { Text(stringResource(R.string.ui_plug_confirm_off)) },
                confirmButton = { androidx.compose.material3.TextButton(onClick = { plugs?.confirmOff() }) { Text(stringResource(R.string.ui_plug_switch_off)) } },
                dismissButton = { androidx.compose.material3.TextButton(onClick = { plugs?.dismissConfirm() }) { Text(stringResource(R.string.cancel)) } },
            )
        }
        val state = ui.home
        val listState = androidx.compose.foundation.lazy.rememberLazyListState()
        ScrollToTopOnRetap(listState)
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            state = listState,
            contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (room != null && !roomUi?.rooms.isNullOrEmpty()) {
                item(key = "room") { RoomCard(room, roomUi!!, ui, plugsUi, home) }
            }
            if (state == null) {
                item {
                    Text(
                        ui.error ?: if (ui.loading) stringResource(R.string.ui_home_loading) else stringResource(R.string.ui_home_pull),
                        Modifier.padding(16.dp),
                        color = if (ui.error != null) MaterialTheme.colorScheme.error else Color.Unspecified,
                    )
                }
                return@LazyColumn
            }
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        MonoLabel(stringResource(R.string.sec_home_title))
                        Text(stringResource(R.string.sec_home_detail), style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text)
                    }
                    state.allGroupedLight?.let { all ->
                        Pill(stringResource(if (state.anyOn) R.string.ui_home_all_off else R.string.ui_home_all_on), strong = true) { home.setGroup(all, on = !state.anyOn) }
                    }
                }
                ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            }
            val suggestions = HomeLogic.suggestions(state, java.time.LocalTime.now().hour)
            if (suggestions.isNotEmpty() || (onLeaving != null && state.anyOn)) {
                item(key = "quick") {
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        if (suggestions.isNotEmpty()) MonoLabel(stringResource(R.string.ts_scene_suggest))
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            suggestions.forEach { sg -> Pill("${sg.room} · ${sg.scene.name}") { home.scene(sg.scene.id) } }
                            if (onLeaving != null && state.anyOn) Pill(stringResource(R.string.ts_leaving_home), strong = true) { onLeaving() }
                        }
                    }
                }
            }
            if (state.groups.isEmpty() && state.otherLights.isEmpty()) {
                item {
                    GlassCard(Modifier.fillMaxWidth(), padding = 16.dp) {
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(stringResource(R.string.ui_home_no_lights), style = MaterialTheme.typography.titleMedium)
                            Text(stringResource(R.string.ui_home_no_lights_hint), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                            Pill(stringResource(R.string.ui_home_open_connections), strong = true) { onOpenConnections() }
                        }
                    }
                }
            }
            val plugList = plugsUi?.plugs
            if (plugs != null && !plugList.isNullOrEmpty()) {
                item(key = "plugs") { PlugsCard(plugList, plugsUi.error, plugs) }
            }
            items(state.groups, key = { it.id }) { g -> GroupCard(g, state.glides, home) }
            if (state.otherLights.isNotEmpty()) {
                item {
                    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
                        Column {
                            Text(stringResource(R.string.ui_other_lights), style = MaterialTheme.typography.titleMedium)
                            state.otherLights.forEach { LightRow(it, state.glides, home) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PlugsCard(list: List<Plug>, error: String?, plugs: PlugsController) {
    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
        Column {
            Text(stringResource(R.string.ui_plugs), style = MaterialTheme.typography.titleMedium)
            error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            list.forEach { p ->
                Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f).alpha(if (p.reachable) 1f else 0.5f)) {
                        Text(p.name, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        val sub = if (!p.reachable) p.error ?: stringResource(R.string.ui_plug_unreachable) else PlugModel.powerLabel(p)
                        sub?.let { MonoLabel(it) }
                    }
                    Switch(checked = p.on, enabled = p.reachable, onCheckedChange = { plugs.set(p.name, it) })
                }
            }
        }
    }
}

@Composable
private fun GroupCard(g: HomeGroup, glides: GlideChoices?, home: HomeController) {
    var expanded by rememberSaveable(g.id) { mutableStateOf(false) }
    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
        Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(g.name, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val lit = g.lights.count { it.on }
                    MonoLabel(stringResource(if (g.kind == "zone") R.string.ui_home_zone_on else R.string.ui_home_on, lit, g.lights.size))
                }
                IconButton(onClick = { expanded = !expanded }) {
                    Icon(if (expanded) LineIcons.Up else LineIcons.Down, stringResource(R.string.ui_lamps))
                }
                Switch(checked = g.on, onCheckedChange = { home.setGroup(g.groupedLight, on = it) })
            }
            BrightnessSlider(g.brightness, g.on) { home.setGroup(g.groupedLight, brightness = it) }
            val glide = GlideLogic.of(g).takeIf { glides != null }
            if (g.scenes.isNotEmpty() || glide != null) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    g.scenes.forEach { s ->
                        Pill(s.name, on = s.active) { home.scene(s.id) }
                    }
                    GlidePill(glide, glides, home)
                }
            }
            if (expanded) g.lights.forEach { LightRow(it, glides, home) }
        }
    }
}

@Composable
private fun LightRow(l: HomeLight, glides: GlideChoices?, home: HomeController) {
    Column(Modifier.padding(top = 8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(l.name, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Switch(checked = l.on, onCheckedChange = { home.setLight(l.id, on = it) })
        }
        if (l.dimmable) BrightnessSlider(l.brightness, l.on) { home.setLight(l.id, brightness = it) }
        val presets = HomeModel.presetsFor(l)
        if (presets.isNotEmpty()) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                presets.forEach { p ->
                    Box(
                        Modifier
                            .size(28.dp)
                            .clip(CircleShape)
                            .background(Color(p.argb))
                                                        .clickable { home.setLight(l.id, color = p.value) },
                    )
                }
            }
        }
        GlidePill(GlideLogic.of(l), glides, home, Modifier.padding(top = 8.dp))
    }
}

/** Sends once the finger lifts (not on every step); shows the local value while dragging. */
@Composable
private fun BrightnessSlider(brightness: Int?, on: Boolean, onSet: (Int) -> Unit) {
    val server = if (on) (brightness ?: 100).toFloat() else 0f
    var dragging by remember { mutableStateOf(false) }
    var value by remember { mutableFloatStateOf(server) }
    if (!dragging) value = server
    Row(verticalAlignment = Alignment.CenterVertically) {
        Slider(
            value = value,
            onValueChange = { dragging = true; value = it },
            onValueChangeFinished = { dragging = false; onSet(value.toInt().coerceIn(0, 100)) },
            valueRange = 0f..100f,
            modifier = Modifier.weight(1f),
        )
        Spacer(Modifier.width(8.dp))
        Text(stringResource(R.string.ui_percent, value.toInt()), style = MaterialTheme.typography.bodySmall, modifier = Modifier.width(40.dp))
    }
}

package io.github.jarvis.companion.ui.front

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.GlassCard
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.MonoLabel
import io.github.jarvis.companion.ui.Pill
import io.github.jarvis.companion.ui.SectionIcon
import io.github.jarvis.companion.ui.Sections

/** Settings > Start screen: which sections are tiles and in which order (for everyone who cannot press and hold). */
@Composable
fun FrontSettingsPage(avail: (String) -> Boolean) {
    val shown = TileChoice.shown(FrontStore.tiles, avail)
    val rest = TileChoice.rest(shown, avail)
    var full by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        LayoutChoice()
        if (FrontStore.screen == StartScreen.CLASSIC) return@Column // the tiles belong to the new layout
        MonoLabel(stringResource(R.string.front_set_tiles, shown.size, FrontLayout.MAX_TILES))
        Text(stringResource(if (full) R.string.front_set_full else R.string.front_set_note), color = if (full) Jarvis.Warn else Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        shown.forEachIndexed { i, id ->
            TileRow(id, on = true, canChange = shown.size > 1, onChange = { full = false; FrontStore.save(shown, TileChoice.remove(shown, id)) }) {
                val name = tileTitle(id)
                IconButton(onClick = { FrontStore.save(shown, TileChoice.moveBy(shown, id, -1)) }, enabled = i > 0) {
                    Icon(Icons.Default.KeyboardArrowUp, name + ": " + stringResource(R.string.cust_up), tint = if (i > 0) Jarvis.Accent else Jarvis.TextMuted)
                }
                IconButton(onClick = { FrontStore.save(shown, TileChoice.moveBy(shown, id, 1)) }, enabled = i < shown.lastIndex) {
                    Icon(Icons.Default.KeyboardArrowDown, name + ": " + stringResource(R.string.cust_down), tint = if (i < shown.lastIndex) Jarvis.Accent else Jarvis.TextMuted)
                }
            }
        }
        if (rest.isNotEmpty()) MonoLabel(stringResource(R.string.front_set_rest), Modifier.padding(top = 8.dp))
        rest.forEach { id ->
            TileRow(id, on = false, canChange = true, onChange = {
                if (shown.size >= FrontLayout.MAX_TILES) full = true else FrontStore.save(shown, TileChoice.add(shown, id))
            }) {}
        }
        Pill(stringResource(R.string.front_set_reset), Modifier.padding(top = 8.dp)) { full = false; FrontStore.resetTiles() }
    }
}

/** Classic (the default) or new; switches at once and can be switched back here at any time. */
@Composable
private fun LayoutChoice() {
    MonoLabel(stringResource(R.string.front_layout))
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Column(Modifier.selectableGroup()) {
            listOf(
                Triple(StartScreen.CLASSIC, R.string.front_layout_classic, R.string.front_layout_classic_sub),
                Triple(StartScreen.NEW, R.string.front_layout_new, R.string.front_layout_new_sub),
            ).forEach { (screen, title, sub) ->
                val on = FrontStore.screen == screen
                Row(
                    Modifier.fillMaxWidth().selectable(on, role = Role.RadioButton) { FrontStore.choose(screen) }.padding(12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    RadioButton(on, null)
                    Column(Modifier.padding(start = 12.dp)) {
                        Text(stringResource(title), color = Jarvis.Text, style = MaterialTheme.typography.bodyLarge)
                        Text(stringResource(sub), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
    Text(stringResource(R.string.front_layout_note), Modifier.padding(bottom = 8.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun TileRow(id: String, on: Boolean, canChange: Boolean, onChange: () -> Unit, buttons: @Composable () -> Unit) {
    GlassCard(Modifier.fillMaxWidth(), padding = 8.dp, border = if (on) Jarvis.Border else Jarvis.BorderSoft) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Row(
                Modifier.weight(1f).toggleable(on, enabled = canChange, role = Role.Switch) { onChange() }.padding(vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Sections.byId(id)?.let { SectionIcon(it) }
                Text(tileTitle(id), Modifier.weight(1f).padding(start = 10.dp), color = if (on) Jarvis.Text else Jarvis.TextMuted)
                Switch(on, null, enabled = canChange)
            }
            buttons()
        }
    }
}

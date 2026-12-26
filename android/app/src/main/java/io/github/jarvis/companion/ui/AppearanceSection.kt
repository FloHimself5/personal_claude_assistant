package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.kit.RadioButton
import io.github.jarvis.companion.ui.kit.Switch

private fun accentName(a: Accent) = when (a) {
    Accent.BLUE -> R.string.accent_blue
    Accent.PINK -> R.string.accent_pink
    Accent.GREEN -> R.string.accent_green
    Accent.PURPLE -> R.string.accent_purple
    Accent.ORANGE -> R.string.accent_orange
    Accent.TEAL -> R.string.accent_teal
}

@Composable
private fun ChoiceRow(selected: Boolean, label: String, swatch: Color? = null, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(enabled = !selected, onClick = onClick).padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RadioButton(selected = selected, onClick = null)
        Text(label, Modifier.padding(12.dp).weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.bodyLarge)
        if (swatch != null) Swatch(swatch)
    }
}

@Composable
private fun Swatch(c: Color) {
    androidx.compose.foundation.layout.Box(Modifier.padding(end = 8.dp).size(20.dp).clip(CircleShape).background(c))
}

/** More → Settings → Appearance: the look (always dark or like the phone), the accent (instance colour or a fixed one), the app icon. */
@Composable
fun AppearanceSection() {
    SettingsAnchor("appearance/theme") { MonoLabel(stringResource(R.string.appearance_mode)) }
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Column {
            // "Light" is no longer offered, but stays visible for whoever had chosen it
            listOfNotNull(ThemeMode.DARK to R.string.mode_dark, ThemeMode.SYSTEM to R.string.mode_system, (ThemeMode.LIGHT to R.string.mode_light).takeIf { Appearance.mode == ThemeMode.LIGHT }).forEach { (m, label) ->
                ChoiceRow(Appearance.mode == m, stringResource(label)) { Appearance.chooseMode(m) }
            }
        }
    }
    Text(stringResource(R.string.appearance_mode_note), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, modifier = Modifier.padding(top = 4.dp))
    SettingsAnchor("appearance/accent") { MonoLabel(stringResource(R.string.appearance_scheme), Modifier.padding(top = 8.dp)) }
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Column {
            val inst = AccentChoice.fromColor(Appearance.instanceColor)
            ChoiceRow(
                Appearance.choice == AccentChoice.INSTANCE,
                stringResource(R.string.accent_instance) + " (" + stringResource(accentName(inst)) + ")",
                Color(Palettes.resolve(inst, Appearance.dark).accent),
            ) { Appearance.chooseAccent(AccentChoice.INSTANCE) }
            Accent.entries.forEach { a ->
                ChoiceRow(Appearance.choice == a.id, stringResource(accentName(a)), Color(Palettes.resolve(a, Appearance.dark).accent)) { Appearance.chooseAccent(a.id) }
            }
        }
    }
    Text(stringResource(R.string.appearance_scheme_note), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    AppIconPicker()
}

private fun iconName(v: LauncherVariant) = when (v) {
    LauncherVariant.CYAN -> R.string.icon_cyan
    LauncherVariant.ROSE -> R.string.icon_rose
    LauncherVariant.ORB_BLUE -> R.string.icon_orb_blue
    LauncherVariant.ORB_PINK -> R.string.icon_orb_pink
    LauncherVariant.ORB_GREEN -> R.string.icon_orb_green
    LauncherVariant.ORB_PURPLE -> R.string.icon_orb_purple
    LauncherVariant.ORB_ORANGE -> R.string.icon_orb_orange
    LauncherVariant.ORB_TEAL -> R.string.icon_orb_teal
}

/** Launcher icon: follow the accent (applied when the app goes to the background) or pick one by hand. */
@Composable
private fun AppIconPicker() {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var follow by remember { mutableStateOf(LauncherIcon.followAccent(ctx)) }
    var manual by remember { mutableStateOf(LauncherIcon.manual(ctx) ?: LauncherIcon.variantFor(Appearance.instanceColor)) }
    SettingsAnchor("appearance/icon") { MonoLabel(stringResource(R.string.appearance_icon), Modifier.padding(top = 8.dp)) }
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Column {
            Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.icon_follow_accent), Modifier.padding(vertical = 8.dp).weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.bodyLarge)
                Switch(checked = follow, onCheckedChange = { follow = it; LauncherIcon.setFollowAccent(ctx, it) })
            }
            if (!follow) LauncherVariant.entries.forEach { v ->
                ChoiceRow(manual == v, stringResource(iconName(v))) { manual = v; LauncherIcon.setManual(ctx, v) }
            }
        }
    }
    Text(
        stringResource(if (follow) R.string.icon_follow_hint else R.string.icon_pick_note),
        style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, modifier = Modifier.padding(top = 4.dp),
    )
}

/** More → Settings → Map style. */
@Composable
fun MapStyleSection() {
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        Column(verticalArrangement = Arrangement.spacedBy(0.dp)) {
            listOf(
                MapStyle.AUTO to R.string.map_style_auto,
                MapStyle.OSM to R.string.map_style_osm,
                MapStyle.CLASSIC to R.string.map_style_classic,
                MapStyle.DARK to R.string.map_style_dark,
                MapStyle.HOT to R.string.map_style_hot,
                MapStyle.TOPO to R.string.map_style_topo,
            ).forEach { (s, label) -> ChoiceRow(Appearance.mapStyle == s, stringResource(label)) { Appearance.chooseMapStyle(s) } }
        }
    }
    Text(stringResource(R.string.map_style_note), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
}

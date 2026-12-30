package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.GlideChoices
import io.github.jarvis.companion.data.GlidePalette
import io.github.jarvis.companion.data.GlideSubject
import io.github.jarvis.companion.data.HomeGlide
import io.github.jarvis.companion.ui.kit.ModalBottomSheet

@Composable
private fun language(): String = LocalConfiguration.current.locales[0].language

/** "Colour glide", or the palette while it runs; opens the choice. Nothing where no lamp has colours. */
@Composable
fun GlidePill(subject: GlideSubject?, choices: GlideChoices?, home: HomeController, modifier: Modifier = Modifier) {
    if (subject == null || choices == null) return
    var open by rememberSaveable(subject.targets.first().id) { mutableStateOf(false) }
    val now = subject.now
    val text = if (now == null) stringResource(R.string.ui_glide) else stringResource(R.string.ui_glide_now, choices.paletteName(now, language()))
    Pill(text, modifier, on = now != null) { open = true }
    if (open) GlideSheet(subject, choices, onChoose = { home.glide(subject.targets, it) }, onDismiss = { open = false })
}

/** Palettes and speeds; a tap shows on the lamps at once, so the sheet stays open to try another. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun GlideSheet(subject: GlideSubject, choices: GlideChoices, onChoose: (HomeGlide?) -> Unit, onDismiss: () -> Unit) {
    val now = subject.now
    var speed by rememberSaveable { mutableStateOf(now?.speed ?: choices.default.speed) }
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Column {
                MonoLabel(subject.name)
                Text(stringResource(R.string.ui_glide), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            }
            choices.palettes.forEach { p -> PaletteRow(p, selected = now?.palette == p.id) { onChoose(HomeGlide(p.id, speed)) } }
            MonoLabel(stringResource(R.string.ui_glide_speed))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                choices.speeds.forEach { s ->
                    Pill(s.name(language()), selected = s.id == speed) {
                        speed = s.id
                        if (now != null) onChoose(now.copy(speed = s.id))
                    }
                }
            }
            if (now != null) {
                Pill(stringResource(R.string.ui_glide_end), Modifier.fillMaxWidth(), strong = true) { onChoose(null); onDismiss() }
            }
            Text(stringResource(R.string.ui_glide_hint), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
    }
}

@Composable
private fun PaletteRow(p: GlidePalette, selected: Boolean, onClick: () -> Unit) {
    val fill = if (selected) Jarvis.Text else Jarvis.step(2)
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(Jarvis.Control).background(fill, Jarvis.Control)
            .selectable(selected, role = Role.RadioButton, onClick = onClick).padding(horizontal = 14.dp, vertical = 10.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(p.name(language()), Modifier.weight(1f), style = MaterialTheme.typography.labelLarge, color = if (selected) Jarvis.BgBottom else Jarvis.Text)
        PaletteStrip(p)
    }
}

/** The colours side by side, in the order of the glide. */
@Composable
private fun PaletteStrip(p: GlidePalette) {
    Row(Modifier.width(120.dp).height(20.dp).clip(RoundedCornerShape(6.dp))) {
        p.colors.forEach { c -> Box(Modifier.weight(1f).fillMaxHeight().background(Color(c))) }
    }
}

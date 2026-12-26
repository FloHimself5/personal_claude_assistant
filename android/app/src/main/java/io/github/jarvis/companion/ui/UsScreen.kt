package io.github.jarvis.companion.ui

import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.PresenceInfo
import io.github.jarvis.companion.data.UsParse

/** Us: private swipe deck (drag right = yes, left = no, or tap), matches, done items and date-night proposals. */
@Composable
fun UsScreen(us: UsController, household: Boolean = false) {
    val ui by us.state.collectAsState()
    LaunchedEffect(Unit) { us.refresh() }
    var draft by rememberSaveable { mutableStateOf("") }
    var whoSees by rememberSaveable { mutableStateOf(false) }
    if (whoSees) WhoSeesWhat(us::privacyPage) { whoSees = false }
    val b = ui.bucket
    var doneFor by remember { mutableStateOf<Pair<Int, String>?>(null) }
    doneFor?.let { (id, title) ->
        var note by remember(id) { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { doneFor = null },
            title = { Text(title) },
            text = { OutlinedTextField(note, { note = it }, singleLine = true, label = { Text(stringResource(R.string.us_done_note)) }) },
            confirmButton = { TextButton({ us.done(id, note.trim()); doneFor = null }) { Text(stringResource(R.string.us_done)) } },
            dismissButton = { TextButton({ doneFor = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        ui.error?.let { e -> item { Text(e, style = MaterialTheme.typography.bodySmall) } }
        ui.message?.let { m ->
            item {
                Text(if (m == "match") stringResource(R.string.us_match) else m, style = MaterialTheme.typography.titleSmall)
            }
        }
        ui.presence?.let { pres -> item(key = "presence") { PresenceCard(pres, us) } }
        if (household) item(key = "who-sees") { TextButton({ whoSees = true }) { Text(stringResource(R.string.wsw_title)) } }
        item {
            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                OutlinedTextField(draft, { draft = it }, Modifier.weight(1f), singleLine = true, label = { Text(stringResource(R.string.us_add_hint)) })
                TextButton(onClick = { if (draft.isNotBlank()) { us.add(draft, "try"); draft = "" } }) { Text(stringResource(R.string.us_add)) }
            }
        }
        item { Text(stringResource(R.string.us_deck), style = MaterialTheme.typography.titleMedium) }
        val top = b?.deck?.firstOrNull()
        if (top == null) {
            item { Text(stringResource(R.string.us_deck_empty), style = MaterialTheme.typography.bodySmall) }
        } else {
            item(key = "deck-${top.id}") {
                var dx by remember { mutableFloatStateOf(0f) }
                val progress = UsParse.dragProgress(dx / LocalDensity.current.density)
                val tint = if (progress > 0f) Color(0xFF2E9E5B).copy(alpha = 0.35f * progress) else Color(0xFFD14B4B).copy(alpha = 0.35f * -progress)
                Card(
                    colors = CardDefaults.cardColors(containerColor = tint.compositeOver(MaterialTheme.colorScheme.surfaceVariant)),
                    modifier = Modifier.fillMaxWidth().graphicsLayer { translationX = dx; rotationZ = progress * 6f }.pointerInput(top.id) {
                        detectHorizontalDragGestures(
                            onDragEnd = { UsParse.swipeVote(dx / density)?.let { us.swipe(top.id, it) }; dx = 0f },
                            onDragCancel = { dx = 0f },
                        ) { _, d -> dx += d }
                    },
                ) {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(top.title, style = MaterialTheme.typography.titleLarge)
                        Text(kindLabel(top.kind), style = MaterialTheme.typography.bodySmall)
                        if (progress != 0f) Text(stringResource(if (progress > 0f) R.string.us_yes else R.string.us_no), style = MaterialTheme.typography.titleMedium)
                        Text(stringResource(R.string.us_private_note), style = MaterialTheme.typography.bodySmall)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton({ us.swipe(top.id, "no") }) { Text(stringResource(R.string.us_no)) }
                            OutlinedButton({ us.swipe(top.id, "maybe") }) { Text(stringResource(R.string.us_maybe)) }
                            Button({ us.swipe(top.id, "yes") }) { Text(stringResource(R.string.us_yes)) }
                        }
                    }
                }
            }
        }
        item { Text(stringResource(R.string.us_matches), style = MaterialTheme.typography.titleMedium) }
        items(b?.matches.orEmpty(), key = { "m${it.id}" }) { m ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Text(m.title, Modifier.weight(1f))
                TextButton({ doneFor = m.id to m.title }) { Text(stringResource(R.string.us_done)) }
            }
        }
        items(b?.done.orEmpty(), key = { "d${it.id}" }) { d ->
            Text("${UsParse.dateLabel(d.doneAt)}  ${d.title}" + if (d.doneNote.isNotEmpty()) " - ${d.doneNote}" else "", style = MaterialTheme.typography.bodySmall)
        }
        item { Text(stringResource(R.string.us_date_night), style = MaterialTheme.typography.titleMedium) }
        if (ui.proposals.isEmpty()) item { Text(stringResource(R.string.us_no_evening), style = MaterialTheme.typography.bodySmall) }
        items(ui.proposals.withIndex().toList(), key = { "p${it.index}" }) { (i, p) ->
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("${p.day} ${UsParse.time(p.start)}: ${p.title}", style = MaterialTheme.typography.titleSmall)
                    if (p.hints.isNotEmpty()) Text(p.hints.joinToString("; "), style = MaterialTheme.typography.bodySmall)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button({ us.ask(i + 1, false) }) { Text(stringResource(R.string.us_ask_partner)) }
                        OutlinedButton({ us.ask(i + 1, true) }) { Text(stringResource(R.string.us_surprise)) }
                    }
                }
            }
        }
    }
}

/** Localised label of a bucket kind (unknown kinds are shown as the server sent them). */
@Composable
private fun kindLabel(kind: String): String = when (kind) {
    "trip" -> stringResource(R.string.us_kind_trip)
    "restaurant" -> stringResource(R.string.us_kind_restaurant)
    "activity" -> stringResource(R.string.us_kind_activity)
    "try" -> stringResource(R.string.us_kind_try)
    else -> kind
}

/** The partner's coarse state and my own switch: only this person turns it on; off removes what was shared. */
@Composable
private fun PresenceCard(p: PresenceInfo, us: UsController) {
    val ctx = LocalContext.current
    val strings = remember(ctx) { ctx.appStrings() }
    val partner = p.partnerName ?: stringResource(R.string.us_pres_partner)
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(stringResource(R.string.us_presence), style = MaterialTheme.typography.titleSmall)
            UsParse.partnerLine(p, strings)?.let { Text(it, style = MaterialTheme.typography.titleMedium) }
            Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.us_pres_share))
                    Text(UsParse.mineLine(p, strings), style = MaterialTheme.typography.bodySmall)
                }
                if (p.canSwitch) Switch(p.share, us::sharePresence)
            }
            if (p.share) {
                if (p.paused) TextButton(us::resumePresence) { Text(stringResource(R.string.us_pres_resume)) }
                else TextButton({ us.pausePresence(2.0) }) { Text(stringResource(R.string.us_pres_pause_2h)) }
            }
            if (p.share && !p.location) Text(stringResource(R.string.us_pres_no_location), style = MaterialTheme.typography.bodySmall)
            if (p.share || p.canSwitch) Text(stringResource(if (p.share) R.string.us_pres_share_hint else R.string.us_pres_off_hint, partner), style = MaterialTheme.typography.bodySmall)
        }
    }
}

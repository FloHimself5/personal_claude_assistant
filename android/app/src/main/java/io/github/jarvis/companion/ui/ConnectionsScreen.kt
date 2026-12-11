package io.github.jarvis.companion.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import android.text.format.DateUtils
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.connections.Chip
import io.github.jarvis.companion.connections.ConnLogic
import io.github.jarvis.companion.connections.ConnStatus
import io.github.jarvis.companion.connections.Contacts
import io.github.jarvis.companion.connections.Media
import io.github.jarvis.companion.connections.PhoneCalendar
import io.github.jarvis.companion.health.HcAvailability
import io.github.jarvis.companion.health.HealthAccess
import io.github.jarvis.companion.location.LocationController

private class CardDef(val key: String, val title: String, val blurb: String)

private val GROUPS = listOf(
    "Von diesem Handy" to listOf(
        CardDef("calendar", "Kalender", "Termine aus den Kalendern, die du freigibst"),
        CardDef("health", "Gesundheit", "Schlaf, Schritte und Puls aus Health Connect"),
        CardDef("location", "Orte", "Ankunft und Abfahrt an deinen Orten"),
        CardDef("music", "Musik", "Steuern, was gerade läuft"),
        CardDef("contacts", "Kontakte", "Nur der Kontakt, nach dem Jarvis fragt"),
    ),
    "Zuhause" to listOf(
        CardDef("hue", "Hue", "Lichter über die Bridge"),
        CardDef("home", "Zuhause festlegen", "Wetter, Warnungen und Haltestelle"),
    ),
    "Konten" to listOf(
        CardDef("mail", "Mail", "Posteingang per App-Passwort"),
        CardDef("driving", "Verkehr", "Fahrzeiten und Abfahrtszeit"),
    ),
)

/** Does the phone side have what the card needs? (Server state alone says nothing about a revoked permission.) */
private fun permissionOk(ctx: Context, key: String): Boolean = when (key) {
    "calendar" -> PhoneCalendar.canRead(ctx)
    "location" -> LocationController.hasForeground(ctx)
    "music" -> Media.listenerEnabled(ctx)
    "contacts" -> Contacts.canRead(ctx)
    else -> true
}

fun openAppDetails(ctx: Context) {
    runCatching { ctx.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", ctx.packageName, null)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

@Composable
fun ConnectionsScreen(vm: AppViewModel, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val ctl = vm.connections
    val ui by ctl.state.collectAsStateWithLifecycle()
    var tick by remember { mutableIntStateOf(0) }
    var sheet by remember { mutableStateOf<String?>(null) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++; ctl.refresh() }
    LaunchedEffect(ui.openSheet) { ui.openSheet?.let { sheet = it; ctl.openSheet(null) } }

    Column(modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(
            "Was Jarvis von deinem Handy und deinen Konten nutzt. Alles ist aus, bis du es einschaltest, und Trennen löscht, was gespeichert wurde.",
            style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
        )
        GROUPS.forEach { (group, cards) ->
            MonoLabel(group, Modifier.padding(top = 10.dp))
            cards.forEach { c ->
                val st = ui.statuses[c.key]
                val chip = st?.chip(permissionOk(ctx, c.key) || tick < 0) ?: Chip.OFF
                val sub = ConnLogic.drivingNote(st).takeIf { c.key == "driving" } ?: st?.lastSummary?.let { "Zuletzt: $it" } ?: c.blurb
                GlassCard(Modifier.fillMaxWidth(), onClick = { sheet = c.key }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(c.title, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                            Text(sub, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 2)
                        }
                        ChipView(chip)
                    }
                }
            }
        }
    }
    ui.message?.let { m ->
        AlertDialog(onDismissRequest = { ctl.say(null) }, text = { Text(m) }, confirmButton = { TextButton(onClick = { ctl.say(null) }) { Text("OK") } })
    }
    sheet?.let { key ->
        val def = GROUPS.flatMap { it.second }.first { it.key == key }
        ConnectionSheet(def.title, ui.statuses[key], onClose = { sheet = null; ctl.refresh() }) {
            SheetBody(key, vm, ui, ui.statuses[key], onClose = { sheet = null })
        }
    }
}

@Composable
fun ChipView(chip: Chip) {
    val color = when (chip) {
        Chip.ON -> Jarvis.Ok
        Chip.BASIC -> Jarvis.Warn
        Chip.NEEDS_ACTION -> Jarvis.Warn
        Chip.OFF -> Jarvis.TextMuted
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        GlowDot(Modifier.padding(end = 6.dp).size(8.dp), color = color)
        Text(chip.label, style = MaterialTheme.typography.labelMedium, color = color)
    }
}

/** V02: what is shared, filters, write rights, "zuletzt gesendet", sync and disconnect live in [content]. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ConnectionSheet(title: String, st: ConnStatus?, onClose: () -> Unit, content: @Composable () -> Unit) {
    ModalBottomSheet(onDismissRequest = onClose, containerColor = Jarvis.Panel) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 32.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
                ChipView(st?.chip() ?: Chip.OFF)
            }
            content()
        }
    }
}

/** P08: "Zuletzt gesendet" line. */
@Composable
fun LastSent(st: ConnStatus?, localMs: Long? = null) {
    val text = st?.lastSummary ?: localMs?.takeIf { it > 0 }?.let { DateUtils.getRelativeTimeSpanString(it).toString() }
    MonoLabel("Zuletzt gesendet")
    Text(text ?: "noch nichts", style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text)
}

@Composable
fun SheetButtons(sync: (() -> Unit)?, disconnect: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        if (sync != null) Pill("Jetzt synchronisieren", strong = true, onClick = sync)
        Pill("Trennen", onClick = disconnect)
    }
}

/** After Trennen: the server deleted its copy; the permission itself is revoked in the Android settings. */
@Composable
fun RevokeDialog(what: String, open: () -> Unit, close: () -> Unit) {
    AlertDialog(
        onDismissRequest = close,
        title = { Text("Getrennt") },
        text = { Text("Jarvis hat die gespeicherten Daten gelöscht. Damit die Berechtigung auch auf dem Handy weg ist, entzieh sie in den Android-Einstellungen ($what).") },
        confirmButton = { TextButton(onClick = { open(); close() }) { Text("Einstellungen öffnen") } },
        dismissButton = { TextButton(onClick = close) { Text("Später") } },
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ChoiceChips(options: List<String>, selected: Int, onPick: (Int) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        options.forEachIndexed { i, o -> Pill(o, strong = i == selected) { onPick(i) } }
    }
}

@Composable
private fun SheetBody(key: String, vm: AppViewModel, ui: ConnUi, st: ConnStatus?, onClose: () -> Unit) {
    when (key) {
        "calendar" -> CalendarSheet(vm, st)
        "health" -> HealthSheet(vm, st)
        "location" -> LocationSheet(vm, st)
        "music" -> MusicSheet(vm, st)
        "contacts" -> ContactsSheet(vm, st)
        "hue" -> HueSheet(vm, ui, st)
        "home" -> HomeSheet(vm, ui, st)
        "mail" -> MailSheet(vm, ui, st)
        "driving" -> {
            Text(ConnLogic.drivingNote(st) ?: "Mit Live-Verkehr (TomTom)", style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            Text(
                "Jarvis rechnet Fahrzeit und Abfahrtszeit aus. Ohne Schlüssel auf dem Server ist es eine Schätzung mit Rush-Hour-Aufschlag, ohne Live-Verkehr. " +
                    "Auf Abfahrts-Karten startet \"Navigieren\" die Navigation in Google Maps.",
                style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
            )
            LastSent(st)
        }
    }
}

internal fun healthSettingsIntent(ctx: Context): Intent = HealthAccess.installOrOpenIntent(ctx, HcAvailability.AVAILABLE)

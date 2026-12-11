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
import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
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

private class CardDef(val key: String)

private val GROUPS = listOf(
    R.string.conn_group_phone to listOf("calendar", "health", "location", "music", "contacts").map(::CardDef),
    R.string.conn_group_home to listOf("hue", "home").map(::CardDef),
    R.string.conn_group_accounts to listOf("mail", "lidl", "driving").map(::CardDef),
)

internal fun connCardTitleRes(key: String): Int = when (key) {
    "calendar" -> R.string.conn_calendar_title
    "health" -> R.string.conn_health_title
    "location" -> R.string.conn_location_title
    "music" -> R.string.conn_music_title
    "contacts" -> R.string.conn_contacts_title
    "hue" -> R.string.conn_hue_title
    "home" -> R.string.conn_home_title
    "mail" -> R.string.conn_mail_title
    "lidl" -> R.string.conn_lidl_title
    else -> R.string.conn_driving_title
}

private fun connCardBlurbRes(key: String): Int = when (key) {
    "calendar" -> R.string.conn_calendar_blurb
    "health" -> R.string.conn_health_blurb
    "location" -> R.string.conn_location_blurb
    "music" -> R.string.conn_music_blurb
    "contacts" -> R.string.conn_contacts_blurb
    "hue" -> R.string.conn_hue_blurb
    "home" -> R.string.conn_home_blurb
    "mail" -> R.string.conn_mail_blurb
    "lidl" -> R.string.conn_lidl_blurb
    else -> R.string.conn_driving_blurb
}

/** Does the phone side have what the card needs? (Server state alone says nothing about a revoked permission.) */
internal fun permissionOk(ctx: Context, key: String): Boolean = when (key) {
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
    // Health is a full page now: its card (and any old "open the Health sheet" request) opens that page
    val openCard: (String) -> Unit = { key -> if (EntryPoints.resolve(CONN_CARD + key) is NavTarget.Page) vm.goTo(OPEN_PREFIX + key) else sheet = key }
    LaunchedEffect(ui.openSheet) { ui.openSheet?.let { ctl.openSheet(null); openCard(it) } }

    Column(modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        ServerCard(vm)
        Text(stringResource(R.string.conn_intro), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, modifier = Modifier.padding(top = 6.dp))
        GROUPS.forEach { (group, cards) ->
            MonoLabel(stringResource(group), Modifier.padding(top = 10.dp))
            cards.forEach { c ->
                val st = ui.statuses[c.key]
                val chip = st?.chip(permissionOk(ctx, c.key) || tick < 0) ?: Chip.OFF
                val estimate = if (c.key == "driving" && ConnLogic.drivingNote(st) != null) stringResource(R.string.conn_driving_estimate) else null
                val sub = estimate ?: st?.lastSummary?.let { stringResource(R.string.conn_last, it) } ?: stringResource(connCardBlurbRes(c.key))
                GlassCard(Modifier.fillMaxWidth(), onClick = { openCard(c.key) }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(stringResource(connCardTitleRes(c.key)), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                            Text(sub, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 2)
                        }
                        ChipView(chip)
                    }
                }
            }
        }
    }
    ui.message?.let { m ->
        AlertDialog(onDismissRequest = { ctl.say(null) }, text = { Text(m) }, confirmButton = { TextButton(onClick = { ctl.say(null) }) { Text(stringResource(R.string.ok)) } })
    }
    sheet?.let { key ->
        ConnectionSheet(stringResource(connCardTitleRes(key)), ui.statuses[key], onClose = { sheet = null; ctl.refresh() }) {
            SheetBody(key, vm, ui, ui.statuses[key], onClose = { sheet = null })
        }
    }
}

internal fun chipLabelRes(chip: Chip): Int = when (chip) {
    Chip.ON -> R.string.chip_on
    Chip.BASIC -> R.string.chip_basic
    Chip.NEEDS_ACTION -> R.string.chip_needs_action
    Chip.OFF -> R.string.chip_off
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
        Text(stringResource(chipLabelRes(chip)), style = MaterialTheme.typography.labelMedium, color = color)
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
    MonoLabel(stringResource(R.string.cs_last_sent))
    Text(text ?: stringResource(R.string.cs_nothing_yet), style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text)
}

@Composable
fun SheetButtons(sync: (() -> Unit)?, disconnect: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        if (sync != null) Pill(stringResource(R.string.cs_sync_now), strong = true, onClick = sync)
        Pill(stringResource(R.string.cs_disconnect), onClick = disconnect)
    }
}

/** After Trennen: the server deleted its copy; the permission itself is revoked in the Android settings. */
@Composable
fun RevokeDialog(what: String, open: () -> Unit, close: () -> Unit) {
    AlertDialog(
        onDismissRequest = close,
        title = { Text(stringResource(R.string.cs_revoke_title)) },
        text = { Text(stringResource(R.string.cs_revoke_text, what)) },
        confirmButton = { TextButton(onClick = { open(); close() }) { Text(stringResource(R.string.cs_open_settings)) } },
        dismissButton = { TextButton(onClick = close) { Text(stringResource(R.string.cs_later)) } },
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
        "lidl" -> LidlSheet(vm, ui, st)
        "driving" -> {
            Text(if (ConnLogic.drivingNote(st) != null) stringResource(R.string.conn_driving_estimate) else stringResource(R.string.cs_driving_live), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
            Text(
                stringResource(R.string.cs_driving_text),
                style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
            )
            LastSent(st)
        }
    }
}

private const val CONN_CARD = "conn:"

internal fun healthSettingsIntent(ctx: Context): Intent = HealthAccess.installOrOpenIntent(ctx, HcAvailability.AVAILABLE)

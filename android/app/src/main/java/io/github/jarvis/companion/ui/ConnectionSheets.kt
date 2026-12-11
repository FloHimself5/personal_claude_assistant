package io.github.jarvis.companion.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.location.Geocoder
import android.location.LocationManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import io.github.jarvis.companion.connections.CalLogic
import io.github.jarvis.companion.connections.CalWindow
import io.github.jarvis.companion.connections.CalendarPrefs
import io.github.jarvis.companion.connections.CalendarWork
import io.github.jarvis.companion.connections.Coach
import io.github.jarvis.companion.connections.ConnStatus
import io.github.jarvis.companion.connections.Contacts
import io.github.jarvis.companion.connections.MailProviders
import io.github.jarvis.companion.connections.Media
import io.github.jarvis.companion.connections.PhoneCalendar
import io.github.jarvis.companion.location.LocationSettings
import io.github.jarvis.companion.location.TrackMode
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

@Composable
private fun SwitchRow(title: String, detail: String?, checked: Boolean, enabled: Boolean = true, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge, color = Jarvis.Text)
            detail?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted) }
        }
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}

// ---- Kalender (C01, C02, P01-P03) ----------------------------------------------------------------

@Composable
fun CalendarSheet(vm: AppViewModel, st: ConnStatus?) {
    val ctx = LocalContext.current
    val ctl = vm.connections
    val scope = rememberCoroutineScope()
    val prefs = remember { CalendarPrefs(ctx) }
    var tick by remember { mutableIntStateOf(0) }
    var revoke by remember { mutableStateOf(false) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    var selected by remember { mutableStateOf(prefs.selected) }
    var window by remember { mutableStateOf(prefs.window) }
    var notes by remember { mutableStateOf(prefs.notes) }
    var attendees by remember { mutableStateOf(prefs.attendees) }
    val canRead = remember(tick) { PhoneCalendar.canRead(ctx) }
    val canWrite = remember(tick) { PhoneCalendar.canWrite(ctx) }
    val calendars = remember(tick, canRead) { PhoneCalendar.list(ctx) }
    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { tick++ }

    fun push() {
        ctl.save("calendar", JSONObject().put("share_notes", notes).put("share_attendees", attendees))
        CalendarWork.schedule(ctx)
        CalendarWork.syncNow(ctx)
    }

    Text(
        stringResource(R.string.cs_cal_intro),
        style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
    )
    if (!canRead) {
        Pill(stringResource(R.string.cs_cal_allow), strong = true) { perm.launch(arrayOf(Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR)) }
    } else {
        MonoLabel(stringResource(R.string.cs_cal_calendars))
        if (calendars.isEmpty()) Text(stringResource(R.string.cs_cal_none), color = Jarvis.TextMuted)
        calendars.forEach { c ->
            SwitchRow(c.name, c.account, CalLogic.isOn(c.id, selected)) { on ->
                selected = if (on) selected + c.id else selected - c.id
                prefs.selected = selected
                push()
            }
        }
        MonoLabel(stringResource(R.string.cs_cal_past))
        ChoiceChips(CalWindow.PAST.map { if (it == 0) stringResource(R.string.cs_cal_from_today) else stringResource(R.string.cs_days, it) }, CalWindow.PAST.indexOf(window.pastDays)) {
            window = window.copy(pastDays = CalWindow.PAST[it]); prefs.window = window; push()
        }
        MonoLabel(stringResource(R.string.cs_cal_future))
        ChoiceChips(CalWindow.FUTURE.map { stringResource(R.string.cs_days, it) }, CalWindow.FUTURE.indexOf(window.futureDays)) {
            window = window.copy(futureDays = CalWindow.FUTURE[it]); prefs.window = window; push()
        }
        MonoLabel(stringResource(R.string.cs_details))
        SwitchRow(stringResource(R.string.cs_notes), stringResource(R.string.cs_notes_sub), notes) { notes = it; prefs.notes = it; push() }
        SwitchRow(stringResource(R.string.cs_attendees), stringResource(R.string.cs_attendees_sub), attendees) { attendees = it; prefs.attendees = it; push() }
        MonoLabel(stringResource(R.string.cs_write))
        if (canWrite) {
            Text(stringResource(R.string.cs_write_on), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        } else {
            Text(stringResource(R.string.cs_write_off), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            Pill(stringResource(R.string.cs_write_allow)) { perm.launch(arrayOf(Manifest.permission.WRITE_CALENDAR)) }
        }
    }
    LastSent(st, prefs.lastSyncMs)
    SheetButtons(sync = { scope.launch { PhoneCalendar.sync(ctx); ctl.refresh() } }, disconnect = {
        ctl.disconnect("calendar") {
            CalendarWork.cancelAll(ctx)
            prefs.clear(); selected = emptySet(); revoke = true
        }
    })
    if (revoke) RevokeDialog(stringResource(R.string.cs_rv_calendar), { openAppDetails(ctx) }) { revoke = false }
}

// ---- Gesundheit (G01), Orte (L01) ----------------------------------------------------------------

@Composable
fun HealthSheet(vm: AppViewModel, st: ConnStatus?) {
    val ctx = LocalContext.current
    var revoke by remember { mutableStateOf(false) }
    HealthSection(vm, serverEnabled = null, onViewTrends = null)
    LastSent(st)
    SheetButtons(sync = { vm.healthSyncNow(); vm.connections.refresh() }, disconnect = { vm.connections.disconnect("health") { revoke = true } })
    // Training (gym log): this instance's own workouts, shown when the server has the workouts feature
    val features = vm.state.collectAsStateWithLifecycle().value.status?.features
    if (features?.get("workouts") == true) TrainingSection(vm.training) { HcWriteRow() }
    if (revoke) RevokeDialog(stringResource(R.string.cs_rv_health), { runCatching { ctx.startActivity(healthSettingsIntent(ctx).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }) { revoke = false }
}

@Composable
fun LocationSheet(vm: AppViewModel, st: ConnStatus?) {
    val ctx = LocalContext.current
    var revoke by remember { mutableStateOf(false) }
    LocationSection(vm, onModeChanged = { m -> vm.connections.save("location", JSONObject().put("zones_only", m == TrackMode.ZONES)) })
    LastSent(st, LocationSettings.get(ctx).state.value.lastUploadMs)
    SheetButtons(sync = { io.github.jarvis.companion.location.LocationController.sendNow(ctx); vm.connections.refresh() }, disconnect = {
        vm.connections.disconnect("location") {
            LocationSettings.get(ctx).setMode(TrackMode.OFF)
            io.github.jarvis.companion.location.LocationController.apply(ctx)
            revoke = true
        }
    })
    if (revoke) RevokeDialog(stringResource(R.string.cs_rv_location), { openAppDetails(ctx) }) { revoke = false }
}

// ---- Musik (S01, F01) ----------------------------------------------------------------------------

@Composable
fun MusicSheet(vm: AppViewModel, st: ConnStatus?) {
    val ctx = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    var revoke by remember { mutableStateOf(false) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    val on = remember(tick) { Media.listenerEnabled(ctx) }
    LaunchedEffect(on) {
        // the card is "on" once the phone can read the sessions; "needs action" when it was enabled but access is gone
        vm.connections.save("music", JSONObject().put("enabled", true).put("permission", if (on) "granted" else "missing"))
    }
    Text(
        stringResource(R.string.cs_music_intro),
        style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
    )
    NotificationCoach(on)
    LastSent(st)
    SheetButtons(sync = null, disconnect = {
        vm.connections.disconnect("music") { revoke = true }
    })
    if (revoke) RevokeDialog(stringResource(R.string.cs_rv_notif), { runCatching { ctx.startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }) { revoke = false }
}

/** F01: step by step through "restricted settings" for sideloaded apps; re-checks on resume and ticks the steps. */
@Composable
fun NotificationCoach(listenerOn: Boolean) {
    val ctx = LocalContext.current
    val prefs = remember { ctx.getSharedPreferences("coach", Context.MODE_PRIVATE) }
    var tick by remember { mutableIntStateOf(0) }
    var opened by remember { mutableStateOf(prefs.getBoolean("opened", false)) }
    var allowed by remember { mutableStateOf(prefs.getBoolean("allowed", false)) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    val steps = remember(tick, opened, allowed, listenerOn) { Coach.steps(Build.VERSION.SDK_INT, Build.MANUFACTURER, opened, allowed, listenerOn) }
    if (Coach.complete(steps)) {
        Text(stringResource(R.string.cs_coach_on), color = Jarvis.Ok, style = MaterialTheme.typography.bodyMedium)
        return
    }
    val restricted = Coach.needsRestrictedStep(Build.VERSION.SDK_INT)
    steps.forEachIndexed { i, s ->
        GlassCard(Modifier.fillMaxWidth()) {
            Text((if (s.done) "✓ " else "${i + 1}. ") + stringResource(s.titleRes), style = MaterialTheme.typography.titleSmall, color = if (s.done) Jarvis.Ok else Jarvis.Text)
            if (!s.done) Text(stringResource(s.hintRes), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        if (restricted && !(opened || allowed)) Pill(stringResource(R.string.cs_open_app_info), strong = true) {
            opened = true; prefs.edit().putBoolean("opened", true).apply(); openAppDetails(ctx)
        }
        if (restricted && opened && !allowed) Pill(stringResource(R.string.cs_i_allowed)) { allowed = true; prefs.edit().putBoolean("allowed", true).apply() }
        if (!restricted || allowed) Pill(stringResource(R.string.cs_open_access), strong = true) {
            runCatching { ctx.startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
        }
    }
}

// ---- Kontakte (K01) ------------------------------------------------------------------------------

@Composable
fun ContactsSheet(vm: AppViewModel, st: ConnStatus?) {
    val ctx = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    var revoke by remember { mutableStateOf(false) }
    val ok = remember(tick) { Contacts.canRead(ctx) }
    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        tick++
        vm.connections.save("contacts", JSONObject().put("enabled", granted))
    }
    Text(
        stringResource(R.string.cs_contacts_intro),
        style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
    )
    if (!ok) Pill(stringResource(R.string.cs_contacts_allow), strong = true) { perm.launch(Manifest.permission.READ_CONTACTS) }
    else Text(stringResource(R.string.cs_access_granted), color = Jarvis.Ok)
    LastSent(st)
    SheetButtons(sync = null, disconnect = { vm.connections.disconnect("contacts") { revoke = true } })
    if (revoke) RevokeDialog(stringResource(R.string.cs_rv_contacts), { openAppDetails(ctx) }) { revoke = false }
}

// ---- Hue (H01) -----------------------------------------------------------------------------------

@Composable
fun HueSheet(vm: AppViewModel, ui: ConnUi, st: ConnStatus?) {
    val ctx = LocalContext.current
    val paired = st?.state == "on"
    Text(
        if (paired) stringResource(R.string.cs_hue_paired) else stringResource(R.string.cs_hue_intro),
        style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
    )
    val busy = ui.hue?.state in setOf("searching", "waiting_button")
    if (!busy) Pill(if (paired) stringResource(R.string.cs_hue_pair_again) else stringResource(R.string.cs_hue_pair), strong = !paired) { vm.connections.pairHue() }
    ui.hue?.let { h ->
        Text(h.text(ctx), style = MaterialTheme.typography.titleSmall, color = if (h.state == "paired") Jarvis.Ok else if (h.state in setOf("failed", "timeout")) Jarvis.Error else Jarvis.Text)
    }
    if (paired) Text(stringResource(R.string.cs_hue_restart), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    LastSent(st)
    SheetButtons(sync = null, disconnect = { vm.connections.disconnect("hue") {} })
}

// ---- Zuhause festlegen (W01) ---------------------------------------------------------------------

/** One fix for "Aktuellen Ort verwenden": a fresh one where possible, else the newest known. */
@SuppressLint("MissingPermission")
suspend fun currentPlace(ctx: Context): android.location.Location? = withContext(Dispatchers.Main) {
    val lm = ctx.getSystemService(LocationManager::class.java) ?: return@withContext null
    val providers = listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER).filter { runCatching { lm.isProviderEnabled(it) }.getOrDefault(false) }
    val known = providers.mapNotNull { runCatching { lm.getLastKnownLocation(it) }.getOrNull() }.maxByOrNull { it.time }
    if (Build.VERSION.SDK_INT < 30 || providers.isEmpty()) return@withContext known
    kotlinx.coroutines.suspendCancellableCoroutine { cont ->
        runCatching {
            lm.getCurrentLocation(providers.first(), null, ctx.mainExecutor) { loc -> if (cont.isActive) cont.resumeWith(Result.success(loc ?: known)) }
        }.onFailure { if (cont.isActive) cont.resumeWith(Result.success(known)) }
    }
}

@Suppress("DEPRECATION")
suspend fun geocode(ctx: Context, address: String): Triple<Double, Double, String>? = withContext(Dispatchers.IO) {
    if (!Geocoder.isPresent()) return@withContext null
    runCatching { Geocoder(ctx).getFromLocationName(address, 1)?.firstOrNull() }.getOrNull()
        ?.let { Triple(it.latitude, it.longitude, address.take(80)) }
}

@Composable
fun HomeSheet(vm: AppViewModel, ui: ConnUi, st: ConnStatus?) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var address by remember { mutableStateOf("") }
    var hint by remember { mutableStateOf<String?>(null) }
    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        if (r.values.any { it }) scope.launch { useHere(ctx, vm, { hint = it }) } else hint = ctx.getString(R.string.cs_home_no_perm)
    }
    val label = st?.settings?.optString("label").orEmpty()
    Text(
        stringResource(R.string.cs_home_intro) + " " +
            (if (label.isNotEmpty()) stringResource(R.string.cs_home_now, label) else stringResource(R.string.cs_home_unset)),
        style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
    )
    Pill(stringResource(R.string.cs_use_here), strong = true) {
        if (io.github.jarvis.companion.location.LocationController.hasForeground(ctx)) scope.launch { useHere(ctx, vm) { hint = it } }
        else perm.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
    }
    OutlinedTextField(address, { address = it }, label = { Text(stringResource(R.string.cs_or_address)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
    Text(stringResource(R.string.cs_address_note), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    Pill(stringResource(R.string.cs_use_address), enabled = address.isNotBlank() && !ui.busy) {
        scope.launch {
            val g = geocode(ctx, address)
            if (g == null) hint = ctx.getString(R.string.cs_address_missing) else vm.connections.setHome(g.first, g.second, g.third)
        }
    }
    hint?.let { Text(it, color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
    LastSent(st)
    SheetButtons(sync = null, disconnect = { vm.connections.disconnect("home") {} })
}

private suspend fun useHere(ctx: Context, vm: AppViewModel, hint: (String) -> Unit) {
    val loc = currentPlace(ctx)
    if (loc == null) hint(ctx.getString(R.string.cs_no_location))
    else vm.connections.setHome(loc.latitude, loc.longitude, ctx.getString(R.string.cs_here))
}

// ---- Mail (M01) ----------------------------------------------------------------------------------

@Composable
fun MailSheet(vm: AppViewModel, ui: ConnUi, st: ConnStatus?) {
    val ctx = LocalContext.current
    var providerIdx by remember { mutableIntStateOf(0) }
    val provider = MailProviders.ALL[providerIdx]
    var user by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var host by remember { mutableStateOf("") }
    var port by remember { mutableStateOf("993") }
    var result by remember { mutableStateOf<Pair<Boolean, String>?>(null) }
    Text(
        if (st?.state == "on") stringResource(R.string.cs_mail_connected, st.source ?: "Mail") else stringResource(R.string.cs_mail_intro),
        style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
    )
    MonoLabel(stringResource(R.string.cs_provider))
    ChoiceChips(MailProviders.ALL.map { it.labelRes?.let { r -> stringResource(r) } ?: it.label }, providerIdx) { providerIdx = it; result = null }
    provider.steps.forEachIndexed { i, s -> Text("${i + 1}. " + stringResource(s), style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text) }
    provider.link?.let { link ->
        Pill(stringResource(R.string.cs_open_account)) { runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(link)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }
    }
    OutlinedTextField(user, { user = it }, label = { Text(stringResource(R.string.cs_mail_user)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
    OutlinedTextField(
        password, { password = it }, label = { Text(stringResource(R.string.cs_mail_password)) }, singleLine = true,
        visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth(),
    )
    if (provider.needsHost) {
        OutlinedTextField(host, { host = it }, label = { Text(stringResource(R.string.cs_mail_host)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(port, { port = it }, label = { Text(stringResource(R.string.ui_port)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
    }
    Pill(stringResource(R.string.cs_test_save), strong = true, enabled = MailProviders.valid(provider, user, password, host) && !ui.busy) {
        vm.connections.saveMail(MailProviders.body(provider, user, password, host, port)) { ok, msg ->
            result = ok to msg
            if (ok) password = ""
        }
    }
    result?.let { (ok, msg) -> Text(msg, color = if (ok) Jarvis.Ok else Jarvis.Error, style = MaterialTheme.typography.bodyMedium) }
    LastSent(st)
    SheetButtons(sync = null, disconnect = { vm.connections.disconnect("mail") {} })
}

package io.github.jarvis.companion.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.text.format.DateUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.location.LocationController
import io.github.jarvis.companion.location.LocationSettings
import io.github.jarvis.companion.location.TrackMode

private const val HOME_MAX_AGE_MS = 15 * 60_000L
private const val HOME_MAX_ACC = 100f

private fun openAppSettings(ctx: Context) {
    val i = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", ctx.packageName, null))
    runCatching { ctx.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

private fun ago(ms: Long?): String = ms?.let { DateUtils.getRelativeTimeSpanString(it).toString() } ?: "never"

private enum class Explain { BACKGROUND, BATTERY, HOME }

@Composable
fun LocationSection(vm: AppViewModel, onModeChanged: (TrackMode) -> Unit = {}) {
    val ctx = LocalContext.current
    val settings = remember { LocationSettings.get(ctx) }
    val loc by settings.state.collectAsStateWithLifecycle()
    // Bumped on resume and after permission results, so the checks below are re-read.
    var tick by remember { mutableIntStateOf(0) }
    var explain by remember { mutableStateOf<Explain?>(null) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        tick++
        vm.refreshZones()
    }

    val fg = remember(tick) { LocationController.hasForeground(ctx) }
    val bg = remember(tick) { LocationController.hasBackground(ctx) }
    val notif = remember(tick) { LocationController.hasNotifications(ctx) }
    val battery = remember(tick) { LocationController.ignoresBatteryOptimizations(ctx) }

    val fgLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        tick++
        LocationController.apply(ctx)
    }
    val bgLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        tick++
        if (!ok) openAppSettings(ctx)
        LocationController.apply(ctx)
    }
    val notifLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        tick++
        LocationController.apply(ctx)
    }

    Text("Location", style = MaterialTheme.typography.titleMedium)
    Text(
        "Nur Orte (empfohlen): Jarvis erfährt nur, wann du einen deiner Orte erreichst oder verlässt. Keine Dauer-Meldung " +
            "in der Statusleiste. Laufend (Significant: etwa alle 500 m / 15 min, Move: etwa alle 50 m / 1 min) sendet deine " +
            "Position dauerhaft; Android zeigt dafür eine stille Mini-Meldung \"Standort aktiv\". " +
            "Abfahrtszeit und Parkplatz profitieren von der laufenden Position.",
        style = MaterialTheme.typography.bodySmall,
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        TrackMode.entries.filter { it != TrackMode.OFF }.forEach { m ->
            FilterChip(
                selected = loc.mode == m,
                onClick = {
                    settings.setMode(m)
                    LocationController.apply(ctx)
                    onModeChanged(m)
                },
                label = { Text(m.label) },
            )
        }
    }

    // ---- permissions checklist ----
    if (loc.mode == TrackMode.ZONES && fg && !bg) {
        PermissionRow("Hintergrund-Standort", "Für Ankunft und Abfahrt bei geschlossener App: \"Immer erlauben\".", "Erlauben") { explain = Explain.BACKGROUND }
    }
    if (!fg) {
        PermissionRow("Location access", "Needed to report your position.", "Allow") {
            fgLauncher.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
        }
    } else if (!bg && loc.mode != TrackMode.ZONES) {
        PermissionRow(
            "Background location",
            "Choose \"Allow all the time\" so positions and arrivals are sent while the app is closed.",
            "Allow all the time",
        ) { explain = Explain.BACKGROUND }
    }
    if (!notif && Build.VERSION.SDK_INT >= 33 && loc.mode in io.github.jarvis.companion.location.TrackModes.FULL) {
        PermissionRow("Notifications", "Android shows a small notification while location is shared.", "Allow") {
            notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }
    if (!battery) {
        PermissionRow(
            "Battery optimisation",
            "Without an exemption Android may stop location sharing after a while.",
            "Exempt",
        ) { explain = Explain.BATTERY }
    }

    // ---- state ----
    val fixText = if (loc.lastFixMs == null) {
        "No position yet"
    } else {
        "Last fix ${ago(loc.lastFixMs)}" + (loc.lastAcc?.let { " · ±${it.toInt()} m" } ?: "")
    }
    val where = loc.inside.sorted().joinToString(", ").ifEmpty { null }
    ClearListItem(
        headlineContent = { Text(fixText) },
        supportingContent = {
            Text(
                buildString {
                    append(if (loc.running) "Service running" else "Service stopped")
                    if (where != null) append(" · at $where")
                    append(" · ${loc.queued} queued · uploaded ${ago(loc.lastUploadMs)}")
                    append(" · ${loc.zones.size} saved place(s)")
                    loc.lastError?.let { append("\nUpload problem: $it") }
                },
            )
        },
    )
    ClearListItem(
        headlineContent = { Text("Pause location") },
        supportingContent = { Text("Stops sharing here and tells Jarvis to drop positions until resumed.") },
        trailingContent = { Switch(checked = loc.paused, onCheckedChange = { vm.setLocationPaused(it) }) },
    )
    ClearListItem(
        headlineContent = { Text("Start on boot") },
        trailingContent = {
            Switch(checked = loc.startOnBoot, onCheckedChange = {
                settings.setStartOnBoot(it)
            })
        },
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(enabled = fg && !loc.paused, onClick = { LocationController.sendNow(ctx) }) { Text("Send now") }
        OutlinedButton(enabled = loc.lastFixMs != null, onClick = { explain = Explain.HOME }) { Text("Set this place as home") }
    }

    when (explain) {
        Explain.BACKGROUND -> AlertDialog(
            onDismissRequest = { explain = null },
            title = { Text("Allow all the time") },
            text = {
                Text(
                    "On the next screen choose \"Allow all the time\". Jarvis then gets your position and " +
                        "arrivals/departures (home, work, …) while the app is closed. A notification shows " +
                        "whenever sharing is active; pause it here at any time.",
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    explain = null
                    bgLauncher.launch(Manifest.permission.ACCESS_BACKGROUND_LOCATION)
                }) { Text("Continue") }
            },
            dismissButton = { TextButton(onClick = { explain = null }) { Text("Not now") } },
        )
        Explain.BATTERY -> AlertDialog(
            onDismissRequest = { explain = null },
            title = { Text("Battery optimisation") },
            text = {
                Text(
                    "Android may stop background apps to save power, which would stop location sharing. " +
                        "The exemption only keeps the service alive; the app still asks for positions sparingly " +
                        "(Significant mode).",
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    explain = null
                    val i = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${ctx.packageName}"))
                    runCatching { ctx.startActivity(i) }.onFailure {
                        runCatching { ctx.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
                    }
                }) { Text("Continue") }
            },
            dismissButton = { TextButton(onClick = { explain = null }) { Text("Not now") } },
        )
        Explain.HOME -> {
            val age = System.currentTimeMillis() - (loc.lastFixMs ?: 0)
            val acc = loc.lastAcc
            val ok = age <= HOME_MAX_AGE_MS && acc != null && acc <= HOME_MAX_ACC && loc.lastLat != null
            AlertDialog(
                onDismissRequest = { explain = null },
                title = { Text("Set as home?") },
                text = {
                    Text(
                        if (ok) {
                            "Save home at your last position (${ago(loc.lastFixMs)}, ±${acc!!.toInt()} m), radius 150 m? " +
                                "It replaces the current home."
                        } else {
                            "The last position is too old or inaccurate (needs < 15 min and ±100 m). " +
                                "Tap \"Send now\", wait a moment, then try again."
                        },
                    )
                },
                confirmButton = {
                    if (ok) {
                        TextButton(onClick = {
                            explain = null
                            vm.saveHome(loc.lastLat!!, loc.lastLon!!)
                        }) { Text("Save") }
                    } else {
                        TextButton(onClick = {
                            explain = null
                            LocationController.sendNow(ctx)
                        }) { Text("Send now") }
                    }
                },
                dismissButton = { TextButton(onClick = { explain = null }) { Text("Cancel") } },
            )
        }
        null -> Unit
    }
}

@Composable
private fun PermissionRow(title: String, why: String, button: String, onClick: () -> Unit) {
    ClearListItem(
        headlineContent = { Text(title) },
        supportingContent = { Text(why) },
        trailingContent = { OutlinedButton(onClick = onClick) { Text(button) } },
    )
}

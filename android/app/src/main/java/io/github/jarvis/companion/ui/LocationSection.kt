package io.github.jarvis.companion.ui

import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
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

import androidx.compose.material3.MaterialTheme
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
import io.github.jarvis.companion.ui.kit.AlertDialog
import io.github.jarvis.companion.ui.kit.FilterChip
import io.github.jarvis.companion.ui.kit.Switch
import io.github.jarvis.companion.ui.kit.TonalButton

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

    Text(stringResource(R.string.sec_location_title), style = MaterialTheme.typography.titleMedium)
    Text(
        stringResource(R.string.loc_intro),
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
                label = { Text(if (m == TrackMode.ZONES) stringResource(R.string.loc_mode_zones) else m.label) },
            )
        }
    }

    // ---- permissions checklist ----
    if (loc.mode == TrackMode.ZONES && fg && !bg) {
        PermissionRow(stringResource(R.string.loc_bg_title), stringResource(R.string.loc_bg_text), stringResource(R.string.loc_allow)) { explain = Explain.BACKGROUND }
    }
    if (!fg) {
        PermissionRow(stringResource(R.string.ui_loc_access), stringResource(R.string.ui_loc_access_why), stringResource(R.string.loc_allow)) {
            fgLauncher.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
        }
    } else if (!bg && loc.mode != TrackMode.ZONES) {
        PermissionRow(
            stringResource(R.string.loc_bg_title),
            stringResource(R.string.ui_loc_bg_why),
            stringResource(R.string.ui_allow_all_the_time),
        ) { explain = Explain.BACKGROUND }
    }
    if (!notif && Build.VERSION.SDK_INT >= 33 && loc.mode in io.github.jarvis.companion.location.TrackModes.FULL) {
        PermissionRow(stringResource(R.string.nt_title), stringResource(R.string.ui_loc_notif_why), stringResource(R.string.loc_allow)) {
            notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }
    if (!battery) {
        PermissionRow(
            stringResource(R.string.ui_battery_optimisation),
            stringResource(R.string.ui_loc_battery_why),
            stringResource(R.string.ui_exempt),
        ) { explain = Explain.BATTERY }
    }

    // ---- state ----
    val fixText = if (loc.lastFixMs == null) {
        stringResource(R.string.ui_loc_no_fix)
    } else {
        stringResource(R.string.ui_loc_last_fix, ago(loc.lastFixMs)) + (loc.lastAcc?.let { " · ±${it.toInt()} m" } ?: "")
    }
    val where = loc.inside.sorted().joinToString(", ").ifEmpty { null }
    ClearListItem(
        headlineContent = { Text(fixText) },
        supportingContent = {
            Text(
                buildString {
                    append(stringResource(if (loc.running) R.string.ui_service_running else R.string.ui_service_stopped))
                    if (where != null) append(" · at $where")
                    append(" · ${loc.queued} queued · uploaded ${ago(loc.lastUploadMs)}")
                    append(" · ${loc.zones.size} saved place(s)")
                    loc.lastError?.let { append("\nUpload problem: $it") }
                },
            )
        },
    )
    ClearListItem(
        headlineContent = { Text(stringResource(R.string.ui_pause_location)) },
        supportingContent = { Text(stringResource(R.string.ui_stops_sharing_here_and_tel)) },
        trailingContent = { Switch(checked = loc.paused, onCheckedChange = { vm.setLocationPaused(it) }) },
    )
    ClearListItem(
        headlineContent = { Text(stringResource(R.string.ui_start_on_boot)) },
        trailingContent = {
            Switch(checked = loc.startOnBoot, onCheckedChange = {
                settings.setStartOnBoot(it)
            })
        },
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        TonalButton(enabled = fg && !loc.paused, onClick = { LocationController.sendNow(ctx) }) { Text(stringResource(R.string.ui_send_now)) }
        TonalButton(enabled = loc.lastFixMs != null, onClick = { explain = Explain.HOME }) { Text(stringResource(R.string.ui_set_this_place_as_home)) }
    }

    when (explain) {
        Explain.BACKGROUND -> AlertDialog(
            onDismissRequest = { explain = null },
            title = { Text(stringResource(R.string.ui_allow_all_the_time)) },
            text = {
                Text(stringResource(R.string.ui_loc_bg_dialog))
            },
            confirmButton = {
                TextButton(onClick = {
                    explain = null
                    bgLauncher.launch(Manifest.permission.ACCESS_BACKGROUND_LOCATION)
                }) { Text(stringResource(R.string.ob_continue)) }
            },
            dismissButton = { TextButton(onClick = { explain = null }) { Text(stringResource(R.string.ui_not_now)) } },
        )
        Explain.BATTERY -> AlertDialog(
            onDismissRequest = { explain = null },
            title = { Text(stringResource(R.string.ui_battery_optimisation)) },
            text = {
                Text(stringResource(R.string.ui_loc_batt_dialog))
            },
            confirmButton = {
                TextButton(onClick = {
                    explain = null
                    val i = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${ctx.packageName}"))
                    runCatching { ctx.startActivity(i) }.onFailure {
                        runCatching { ctx.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
                    }
                }) { Text(stringResource(R.string.ob_continue)) }
            },
            dismissButton = { TextButton(onClick = { explain = null }) { Text(stringResource(R.string.ui_not_now)) } },
        )
        Explain.HOME -> {
            val age = System.currentTimeMillis() - (loc.lastFixMs ?: 0)
            val acc = loc.lastAcc
            val ok = age <= HOME_MAX_AGE_MS && acc != null && acc <= HOME_MAX_ACC && loc.lastLat != null
            AlertDialog(
                onDismissRequest = { explain = null },
                title = { Text(stringResource(R.string.ui_set_as_home)) },
                text = {
                    Text(
                        if (ok) {
                            stringResource(R.string.ui_loc_home_ok, ago(loc.lastFixMs), acc!!.toInt())
                        } else {
                            stringResource(R.string.ui_loc_home_old)
                        },
                    )
                },
                confirmButton = {
                    if (ok) {
                        TextButton(onClick = {
                            explain = null
                            vm.saveHome(loc.lastLat!!, loc.lastLon!!)
                        }) { Text(stringResource(R.string.ui_save)) }
                    } else {
                        TextButton(onClick = {
                            explain = null
                            LocationController.sendNow(ctx)
                        }) { Text(stringResource(R.string.ui_send_now)) }
                    }
                },
                dismissButton = { TextButton(onClick = { explain = null }) { Text(stringResource(R.string.cancel)) } },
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
        trailingContent = { TonalButton(onClick = onClick) { Text(button) } },
    )
}

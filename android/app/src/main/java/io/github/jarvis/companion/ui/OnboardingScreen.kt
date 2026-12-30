package io.github.jarvis.companion.ui

import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
import android.Manifest
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.connections.Onboarding
import io.github.jarvis.companion.connections.PhoneCalendar
import io.github.jarvis.companion.health.HealthAccess
import io.github.jarvis.companion.location.LocationController
import kotlinx.coroutines.launch
import io.github.jarvis.companion.ui.kit.Checkbox
import io.github.jarvis.companion.ui.kit.TextField

/** O01, right after QR pairing: home first, then a suggested checklist whose permission dialogs run in a row. */
@Composable
fun OnboardingScreen(vm: AppViewModel, done: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val ui by vm.connections.state.collectAsStateWithLifecycle()
    var step by rememberSaveable { mutableStateOf(0) }
    BackHandler { if (step > 0) step = 0 else (ctx as? android.app.Activity)?.moveTaskToBack(true) } // never the page hidden behind these steps
    var address by rememberSaveable { mutableStateOf("") }
    var hint by remember { mutableStateOf<String?>(null) }
    var ticked by remember { mutableStateOf(Onboarding.ITEMS.map { it.first }.toSet()) }
    var queue by remember { mutableStateOf<List<String>>(emptyList()) }
    var running by remember { mutableStateOf(false) }
    val state by vm.state.collectAsStateWithLifecycle()
    val household = state.status?.features?.get("household") == true
    var whoSees by remember { mutableStateOf(false) }
    if (whoSees) WhoSeesWhat(vm.us::privacyPage) { whoSees = false }

    fun next() { queue = queue.drop(1) }
    val calL = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { next() }
    val healthL = rememberLauncherForActivityResult(PermissionController.createRequestPermissionResultContract()) { got ->
        if (got.any { it in HealthAccess.DATA }) vm.healthSyncNow()
        next()
    }
    val bgL = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { LocationController.apply(ctx); next() }
    val locL = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        if (r.values.any { it } && Build.VERSION.SDK_INT >= 29) bgL.launch(Manifest.permission.ACCESS_BACKGROUND_LOCATION) else next()
    }
    val notifL = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { next() }
    val homeLoc = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        if (r.values.any { it }) scope.launch { hereHome(ctx, vm) { hint = it } }
    }

    LaunchedEffect(queue, running) {
        if (!running) return@LaunchedEffect
        when (queue.firstOrNull()) {
            null -> { running = false; if ("calendar" in ticked) vm.connections.openSheet("calendar"); vm.finishOnboarding(); done() }
            "calendar" -> calL.launch(arrayOf(Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR))
            "health" -> HealthAccess.client(ctx)?.let { healthL.launch(HealthAccess.requested(it)) } ?: next()
            "location" -> locL.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
            "notifications" -> if (Build.VERSION.SDK_INT >= 33) notifL.launch(Manifest.permission.POST_NOTIFICATIONS) else next()
            else -> next()
        }
    }

    Column(
        Modifier.fillMaxSize().background(Jarvis.BgBottom).statusBarsPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        if (step == 0) {
            MonoLabel(stringResource(R.string.ob_step, 1))
            Text(stringResource(R.string.ob_home_q), style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text)
            Text(stringResource(R.string.ob_home_sub), color = Jarvis.TextMuted)
            Pill(stringResource(R.string.cs_use_here), strong = true) {
                if (LocationController.hasForeground(ctx)) scope.launch { hereHome(ctx, vm) { hint = it } }
                else homeLoc.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
            }
            TextField(address, { address = it }, label = { Text(stringResource(R.string.cs_or_address)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
            Pill(stringResource(R.string.cs_use_address), enabled = address.isNotBlank()) {
                scope.launch {
                    val g = geocode(ctx, address)
                    if (g == null) hint = ctx.getString(R.string.cs_address_missing) else vm.connections.setHome(g.first, g.second, g.third)
                }
            }
            if (ui.homeSet) ui.message?.let { Text(it, color = Jarvis.Ok) }
            hint?.let { Text(it, color = Jarvis.Warn) }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Pill(if (ui.homeSet) stringResource(R.string.ob_continue) else stringResource(R.string.cs_later), strong = ui.homeSet) {
                    vm.connections.say(null); step = 1
                }
            }
        } else {
            MonoLabel(stringResource(R.string.ob_step, 2))
            Text(stringResource(R.string.ob_what_q), style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text)
            Text(stringResource(R.string.ob_what_sub), color = Jarvis.TextMuted)
            val ok = buildSet {
                if (PhoneCalendar.canRead(ctx)) add("calendar")
                if (LocationController.hasForeground(ctx)) add("location")
                if (LocationController.hasNotifications(ctx)) add("notifications")
            }
            Onboarding.ITEMS.forEach { (key, labelRes) ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(key in ticked, { on -> ticked = if (on) ticked + key else ticked - key })
                    Text(stringResource(labelRes) + if (key in ok) " " + stringResource(R.string.ob_already) else "", color = Jarvis.Text)
                }
            }
            val todo = Onboarding.toConnect(ticked, ok)
            Pill(stringResource(Onboarding.buttonLabelRes(todo.size), todo.size), strong = true, enabled = !running) {
                queue = todo; running = true
                if (todo.isEmpty()) { vm.finishOnboarding(); done() }
            }
            Pill(stringResource(R.string.ob_skip)) { vm.finishOnboarding() }
        }
        if (household) {
            Text(stringResource(R.string.wsw_onboarding), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            Pill(stringResource(R.string.wsw_title)) { whoSees = true }
        }
    }
}

private suspend fun hereHome(ctx: android.content.Context, vm: AppViewModel, hint: (String) -> Unit) {
    val loc = currentPlace(ctx)
    if (loc == null) hint(ctx.getString(R.string.ob_no_location))
    else vm.connections.setHome(loc.latitude, loc.longitude, ctx.getString(R.string.cs_here))
}

package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.text.format.DateUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.TextButton

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.health.HcAvailability
import io.github.jarvis.companion.health.HealthAccess
import io.github.jarvis.companion.health.HealthSync

/** Which blocks the Health page shows; pure so it can be unit-tested. */
object HealthPageLogic {
    enum class Tab { TODAY, TRAINING, SYNC }

    /** Today needs the health feature; Training needs workouts; Sync needs both (it carries the workout write-back). */
    fun tabs(health: Boolean, workouts: Boolean): List<Tab> =
        listOfNotNull(if (health) Tab.TODAY else null, if (workouts) Tab.TRAINING else null, if (health && workouts) Tab.SYNC else null)

    /** The page needs a switch only when both parts exist. */
    fun showSwitch(tabs: List<Tab>) = tabs.size > 1

    fun showTrends(serverEnabled: Boolean?, hasDashboard: Boolean) = hasDashboard && serverEnabled != false

    /** Tip for Zepp users: only while no data type is granted, until dismissed. */
    fun showZeppTip(dataGranted: Int, dismissed: Boolean) = dataGranted == 0 && !dismissed
}

private const val TIP_PREFS = "health_ui"
private const val TIP_KEY = "zepp_tip_dismissed"

/** The Health page body: one switch (Today | Training | Sync), then GlassCards. The title comes from the page frame. */
@Composable
fun HealthPage(vm: AppViewModel, features: Map<String, Boolean>?, onViewTrends: (() -> Unit)?) {
    val health = features == null || features["health"] == true
    val workouts = features?.get("workouts") == true
    val tabs = HealthPageLogic.tabs(health, workouts)
    var sel by rememberSaveable { mutableIntStateOf(0) }
    val cur = tabs.getOrNull(sel) ?: tabs.firstOrNull()
    if (HealthPageLogic.showSwitch(tabs)) {
        Segmented(
            tabs.map {
                stringResource(
                    when (it) {
                        HealthPageLogic.Tab.TODAY -> R.string.hs_tab_today
                        HealthPageLogic.Tab.TRAINING -> R.string.ui_wo_title
                        HealthPageLogic.Tab.SYNC -> R.string.ui_health_tab_sync
                    },
                )
            },
            tabs.indexOf(cur),
        ) { sel = it }
    }
    when (cur) {
        HealthPageLogic.Tab.TODAY -> {
            if (workouts) TrainingShortcut(vm.training) { vm.goTo(OPEN_PREFIX + Sections.TRAINING) }
            HealthTodayTab(vm.healthSummary, features?.get("health"))
        }
        HealthPageLogic.Tab.TRAINING -> SettingsAnchor("health/training") { TrainingShortcut(vm.training) { vm.goTo(OPEN_PREFIX + Sections.TRAINING) } }
        HealthPageLogic.Tab.SYNC -> HealthSection(vm, features?.get("health"), onViewTrends, showTitle = false) { HcWriteRow(); TrainingSettingsRows(vm.training) }
        null -> {}
    }
}

@Composable
fun HealthSection(
    vm: AppViewModel,
    serverEnabled: Boolean?,
    onViewTrends: (() -> Unit)? = null,
    showTitle: Boolean = true,
    hcWrite: (@Composable () -> Unit)? = null,
) {
    val ctx = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    val availability = remember(tick) { HealthAccess.availability(ctx) }
    val client = remember(availability) { HealthAccess.client(ctx) }
    var granted by remember { mutableStateOf<Set<String>>(emptySet()) }
    var requested by remember { mutableStateOf<Set<String>>(emptySet()) }
    LaunchedEffect(tick, client) {
        HealthSync.load(ctx)
        if (client != null) {
            requested = HealthAccess.requested(client)
            granted = HealthAccess.granted(client)
        }
    }
    val health by HealthSync.state.collectAsStateWithLifecycle()
    val launcher = rememberLauncherForActivityResult(PermissionController.createRequestPermissionResultContract()) { got ->
        tick++
        if (got.any { it in HealthAccess.DATA }) vm.healthSyncNow()
    }
    var tipGone by remember { mutableStateOf(runCatching { ctx.getSharedPreferences(TIP_PREFS, 0).getBoolean(TIP_KEY, false) }.getOrDefault(false)) }
    val muted = MaterialTheme.typography.bodySmall
    val trends = onViewTrends != null && HealthPageLogic.showTrends(serverEnabled, true)

    if (showTitle || trends) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (showTitle) Text(stringResource(R.string.sec_health_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
            else Spacer(Modifier.weight(1f))
            if (trends) TextButton(onClick = onViewTrends!!) { Text(stringResource(R.string.ui_view_trends)) }
        }
    }
    GlassCard(Modifier.fillMaxWidth()) {
        Text(stringResource(R.string.ui_health_connect), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
        if (serverEnabled == false) {
            Text(stringResource(R.string.ui_health_sync_is_off_on_the_), style = muted, color = Jarvis.TextMuted, modifier = Modifier.padding(top = 4.dp))
        }
        when (availability) {
            HcAvailability.NOT_INSTALLED, HcAvailability.NEEDS_UPDATE -> {
                val update = availability == HcAvailability.NEEDS_UPDATE
                Text(stringResource(if (update) R.string.ui_hc_needs_update else R.string.ui_hc_unavailable), Modifier.padding(top = 8.dp), color = Jarvis.Text)
                Text(stringResource(R.string.ui_built_into_android_14_on_o), style = muted, color = Jarvis.TextMuted)
                OutlinedButton(
                    onClick = { runCatching { ctx.startActivity(HealthAccess.installOrOpenIntent(ctx, availability)) } },
                    modifier = Modifier.padding(top = 8.dp),
                ) { Text(stringResource(if (update) R.string.ui_hc_update else R.string.ui_hc_install)) }
            }
            HcAvailability.AVAILABLE -> {
                val data = granted.count { it in HealthAccess.DATA }
                val missing = requested - granted
                Text(stringResource(R.string.ui_health_access, data, HealthAccess.DATA.size), Modifier.padding(top = 8.dp), color = Jarvis.Text)
                Text(
                    listOf(
                        stringResource(if (HealthAccess.HISTORY in granted) R.string.ui_hc_history_yes else R.string.ui_hc_history_no),
                        stringResource(if (HealthAccess.BACKGROUND in granted) R.string.ui_hc_background_yes else R.string.ui_hc_background_no),
                    ).joinToString(" · "),
                    style = muted, color = Jarvis.TextMuted,
                )
                Text(stringResource(R.string.hs_source) + ": " + stringResource(R.string.hs_source_value), style = muted, color = Jarvis.TextMuted)
                Text(health.today ?: stringResource(R.string.ui_hc_no_data_today), Modifier.padding(top = 8.dp), color = Jarvis.Text)
                val never = stringResource(R.string.ui_never)
                val synced = if (health.syncing) stringResource(R.string.ui_syncing)
                else stringResource(R.string.ui_last_sync, health.lastSyncMs?.let { DateUtils.getRelativeTimeSpanString(it).toString() } ?: never)
                val history = when {
                    health.backfillDone -> stringResource(R.string.ui_hc_history_imported)
                    health.backfillFrom != null -> stringResource(R.string.ui_hc_history_importing, health.backfillFrom.toString())
                    else -> ""
                }
                val lastResult = health.report?.let { stringResource(R.string.ui_hc_last_result, it) }
                Text(
                    buildString {
                        append(synced)
                        health.lastError?.let { append(" · $it") }
                        lastResult?.let { append("\n").append(it) }
                        append(history)
                    },
                    style = muted, color = Jarvis.TextMuted,
                )
                Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (missing.isNotEmpty()) Button(onClick = { launcher.launch(requested) }) { Text(stringResource(R.string.ui_grant_access)) }
                    if (data > 0) FilledTonalButton(onClick = { vm.healthSyncNow() }) { Text(stringResource(R.string.cs_sync_now)) }
                    OutlinedButton(onClick = {
                        runCatching { ctx.startActivity(HealthAccess.installOrOpenIntent(ctx, availability)) }
                    }) { Text(stringResource(R.string.ui_health_connect)) }
                }
                hcWrite?.invoke()
                if (HealthPageLogic.showZeppTip(data, tipGone)) {
                    Row(Modifier.padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(R.string.ui_tip_in_the_zepp_app_enable), style = muted, color = Jarvis.TextMuted, modifier = Modifier.weight(1f))
                        TextButton(onClick = {
                            tipGone = true
                            runCatching { ctx.getSharedPreferences(TIP_PREFS, 0).edit().putBoolean(TIP_KEY, true).apply() }
                        }) { Text(stringResource(R.string.ui_hc_tip_dismiss)) }
                    }
                }
            }
        }
    }
}

/** Today-tab shortcut into Training: shows the running workout, else the invitation to start one. */
@Composable
private fun TrainingShortcut(training: TrainingController, onOpen: () -> Unit) {
    val ui by training.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { training.refresh() }
    val a = ui.active
    GlassCard(Modifier.fillMaxWidth().padding(bottom = 8.dp), onClick = onOpen) {
        Text(stringResource(R.string.ui_wo_title), style = MaterialTheme.typography.titleMedium)
        Text(
            if (a != null) stringResource(R.string.ui_wo_running, a.startedAt.drop(11).take(5), androidx.compose.ui.res.pluralStringResource(R.plurals.ui_wo_sets, a.sets, a.sets)) else stringResource(R.string.ui_wo_shortcut_hint),
            style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
        )
    }
}

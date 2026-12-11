package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.text.format.DateUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton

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

@Composable
fun HealthSection(vm: AppViewModel, serverEnabled: Boolean?, onViewTrends: (() -> Unit)? = null) {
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

    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.sec_health_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
        if (onViewTrends != null && serverEnabled != false) {
            FilledTonalButton(onClick = onViewTrends) { Text(stringResource(R.string.ui_view_trends)) }
        }
    }
    if (serverEnabled == false) {
        Text(stringResource(R.string.ui_health_sync_is_off_on_the_),
            style = MaterialTheme.typography.bodySmall,
        )
    }
    when (availability) {
        HcAvailability.NOT_INSTALLED, HcAvailability.NEEDS_UPDATE -> {
            ClearListItem(
                headlineContent = {
                    Text(if (availability == HcAvailability.NEEDS_UPDATE) "Health Connect needs an update" else "Health Connect not available")
                },
                supportingContent = { Text(stringResource(R.string.ui_built_into_android_14_on_o)) },
            )
            OutlinedButton(onClick = {
                runCatching { ctx.startActivity(HealthAccess.installOrOpenIntent(ctx, availability)) }
            }) { Text(if (availability == HcAvailability.NEEDS_UPDATE) "Update Health Connect" else "Install Health Connect") }
        }
        HcAvailability.AVAILABLE -> {
            val data = granted.count { it in HealthAccess.DATA }
            val missing = requested - granted
            ClearListItem(
                headlineContent = { Text(stringResource(R.string.ui_health_access, data, HealthAccess.DATA.size)) },
                supportingContent = {
                    Text(
                        listOf(
                            if (HealthAccess.HISTORY in granted) "history: yes" else "history: no (only the last 30 days)",
                            if (HealthAccess.BACKGROUND in granted) "background: yes" else "background: no (syncs when the app is open)",
                        ).joinToString(" · "),
                    )
                },
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (missing.isNotEmpty()) Button(onClick = { launcher.launch(requested) }) { Text(stringResource(R.string.ui_grant_access)) }
                OutlinedButton(onClick = {
                    runCatching { ctx.startActivity(HealthAccess.installOrOpenIntent(ctx, availability)) }
                }) { Text(stringResource(R.string.ui_health_connect)) }
            }
            ClearListItem(
                headlineContent = { Text(health.today ?: "No data synced yet today") },
                supportingContent = {
                    Text(
                        buildString {
                            append(
                                if (health.syncing) stringResource(R.string.ui_syncing)
                                else stringResource(R.string.ui_last_sync, health.lastSyncMs?.let { DateUtils.getRelativeTimeSpanString(it).toString() } ?: stringResource(R.string.ui_never)),
                            )
                            health.lastError?.let { append(" · $it") }
                            health.report?.let { append("\nLast result: $it") }
                            append(
                                when {
                                    health.backfillDone -> " · history imported"
                                    health.backfillFrom != null -> " · importing history (at ${health.backfillFrom})"
                                    else -> ""
                                },
                            )
                        },
                    )
                },
            )
            if (data > 0) OutlinedButton(onClick = { vm.healthSyncNow() }) { Text(stringResource(R.string.cs_sync_now)) }
            Text(stringResource(R.string.ui_tip_in_the_zepp_app_enable),
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

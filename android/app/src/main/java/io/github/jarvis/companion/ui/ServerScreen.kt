package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.ServerRow
import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.kit.AlertDialog

/** The admin's Server tab: every instance with a status dot, version, issues and a Restart button (R17). */
@Composable
fun ServerScreen(vm: AppViewModel, modifier: Modifier = Modifier) {
    val ui by vm.server.state.collectAsStateWithLifecycle()
    var confirm by remember { mutableStateOf<ServerRow?>(null) }
    LaunchedEffect(Unit) { vm.server.refresh() }
    Column(modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        ClaudeLoginCard(ui, vm.server)
        Text(stringResource(R.string.inst_counts_only), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        ui.error?.let { Text(it, color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) }
        ui.message?.let { Text(it, color = Jarvis.Ok, style = MaterialTheme.typography.bodySmall) }
        val rows = ui.overview?.rows.orEmpty()
        if (rows.isEmpty() && !ui.loading) Text(stringResource(R.string.inst_none), color = Jarvis.TextMuted)
        rows.forEach { r ->
            GlassCard(Modifier.fillMaxWidth(), tone = if (r.issues > 0) Jarvis.Warn else Color.Unspecified) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    GlowDot(Modifier.size(10.dp), color = if (r.up) Jarvis.Ok else if (r.enabled) Jarvis.Error else Jarvis.TextMuted)
                    Column(Modifier.weight(1f).padding(horizontal = 10.dp)) {
                        Text(r.title, style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
                        val state = stringResource(if (r.up) R.string.inst_up else if (r.enabled) R.string.inst_down else R.string.inst_off)
                        val ver = r.version.ifBlank { "?" }
                        Text(
                            stringResource(R.string.inst_line, state, ver, stringResource(if (r.role == "user") R.string.inst_role_user else R.string.inst_role_admin)),
                            style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
                        )
                        Text(
                            if (r.issues > 0) stringResource(R.string.inst_issues, r.issues) else stringResource(R.string.inst_no_issues),
                            style = MaterialTheme.typography.bodySmall, color = if (r.issues > 0) Jarvis.Warn else Jarvis.TextMuted,
                        )
                        if (r.appVersions.isNotEmpty()) Text(stringResource(R.string.inst_apps, r.appVersions.joinToString(", ")), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                    }
                    Pill(stringResource(if (r.name in ui.restarting) R.string.inst_restarting else R.string.inst_restart), enabled = r.name !in ui.restarting) { confirm = r }
                }
            }
        }
        Pill(stringResource(R.string.inst_refresh), Modifier.padding(top = 4.dp)) { vm.server.refresh() }
    }
    confirm?.let { r ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text(stringResource(R.string.inst_restart_title, r.title)) },
            text = { Text(stringResource(R.string.inst_restart_text)) },
            confirmButton = { TextButton({ vm.server.restart(r.name); confirm = null }) { Text(stringResource(R.string.inst_restart)) } },
            dismissButton = { TextButton({ confirm = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

package io.github.jarvis.companion.ui

import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.text.format.DateUtils
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect

private const val TAILSCALE = "com.tailscale.ipn"

/** True when any network uses a VPN transport (Tailscale is a VPN on Android). */
private fun vpnActive(ctx: Context): Boolean {
    val cm = ctx.getSystemService(ConnectivityManager::class.java) ?: return false
    @Suppress("DEPRECATION")
    return cm.allNetworks.any { cm.getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true }
}

private fun openTailscale(ctx: Context) {
    val intent = ctx.packageManager.getLaunchIntentForPackage(TAILSCALE)
        ?: Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$TAILSCALE"))
    try {
        ctx.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: android.content.ActivityNotFoundException) {
    }
}

@Composable
fun StatusScreen(state: UiState, vm: AppViewModel, modifier: Modifier = Modifier, onViewTrends: (() -> Unit)? = null) {
    val ctx = LocalContext.current
    var vpn by remember { mutableStateOf(vpnActive(ctx)) }
    var confirmUnpair by remember { mutableStateOf(false) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vpn = vpnActive(ctx) }
    LaunchedEffect(Unit) { vm.refreshStatus() }

    Column(
        modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text("Status", style = MaterialTheme.typography.headlineMedium)
        val st = state.status
        ListItem(
            headlineContent = { Text(if (st != null) "Jarvis reachable" else "Jarvis not reachable") },
            supportingContent = {
                Text(
                    when {
                        st != null -> "${st.name} ${st.version} · ${if (st.ready) "ready" else "starting/stopping"} · device ${st.device}"
                        else -> state.statusError ?: "checking…"
                    },
                )
            },
        )
        ListItem(
            headlineContent = { Text(if (vpn) "VPN active" else "VPN not active") },
            supportingContent = { Text(if (vpn) "Tailscale (or another VPN) is connected" else "Jarvis is only reachable over Tailscale") },
        )
        if (!vpn) OutlinedButton(onClick = { openTailscale(ctx) }) { Text("Open Tailscale") }
        ListItem(
            headlineContent = { Text(if (state.connected) "Live updates connected" else "Live updates disconnected") },
            supportingContent = {
                Text(
                    "Last sync: " + (
                        state.lastSync?.let { DateUtils.getRelativeTimeSpanString(it).toString() } ?: "never"
                        ),
                )
            },
        )
        Button(onClick = { vpn = vpnActive(ctx); vm.refreshStatus() }) { Text("Refresh") }

        HorizontalDivider(Modifier.padding(vertical = 8.dp))
        NotificationsSection(vm)

        HorizontalDivider(Modifier.padding(vertical = 8.dp))
        HealthSection(vm, st?.features?.get("health"), onViewTrends)

        if (st?.features?.get("location") != false) {
            HorizontalDivider(Modifier.padding(vertical = 8.dp))
            LocationSection(vm)
        }

        HorizontalDivider(Modifier.padding(vertical = 8.dp))
        Text("Settings", style = MaterialTheme.typography.titleMedium)
        ListItem(headlineContent = { Text("Server") }, supportingContent = { Text(state.serverUrl ?: "–") })
        OutlinedButton(onClick = { confirmUnpair = true }) { Text("Unpair this device") }
    }

    if (confirmUnpair) {
        AlertDialog(
            onDismissRequest = { confirmUnpair = false },
            title = { Text("Unpair?") },
            text = { Text("The token is deleted from this phone. Revoke it on the server too (/app revoke).") },
            confirmButton = { TextButton(onClick = { confirmUnpair = false; vm.unpair() }) { Text("Unpair") } },
            dismissButton = { TextButton(onClick = { confirmUnpair = false }) { Text("Cancel") } },
        )
    }
}

package io.github.jarvis.companion.ui

import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.text.format.DateUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.PairLink
import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.kit.AlertDialog

private const val TAILSCALE = "com.tailscale.ipn"

/** True when any network uses a VPN transport (Tailscale is a VPN on Android). */
internal fun vpnActive(ctx: Context): Boolean {
    val cm = ctx.getSystemService(ConnectivityManager::class.java) ?: return false
    @Suppress("DEPRECATION")
    return cm.allNetworks.any { cm.getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true }
}

internal fun openTailscale(ctx: Context) {
    val intent = ctx.packageManager.getLaunchIntentForPackage(TAILSCALE)
        ?: Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$TAILSCALE"))
    try {
        ctx.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: android.content.ActivityNotFoundException) {
    }
}

/** The "Jarvis server" card at the top of Connections: reachability, VPN, live updates, server URL, unpair and re-pair QR. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
fun ServerCard(vm: AppViewModel) {
    val ctx = LocalContext.current
    val state by vm.state.collectAsStateWithLifecycle()
    var vpn by remember { mutableStateOf(vpnActive(ctx)) }
    var confirmUnpair by remember { mutableStateOf(false) }
    var changeServer by remember { mutableStateOf(false) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vpn = vpnActive(ctx) }
    LaunchedEffect(Unit) { vm.refreshStatus() }
    val st = state.status
    val prompt = stringResource(R.string.srv_scan_prompt)
    val scanner = rememberLauncherForActivityResult(ScanContract()) { result ->
        result.contents?.let(PairLink::parse)?.let(vm::pair)
    }

    GlassCard(Modifier.fillMaxWidth(), tone = if (st == null && state.statusError != null) Jarvis.Warn else Color.Unspecified) {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            MonoLabel(stringResource(R.string.srv_title))
            Text(
                stringResource(if (st != null) R.string.srv_reachable else R.string.srv_unreachable),
                style = MaterialTheme.typography.titleMedium, color = if (st != null) Jarvis.Text else Jarvis.Warn,
            )
            Text(
                if (st != null) {
                    stringResource(R.string.srv_detail, st.name, st.version, stringResource(if (st.ready) R.string.srv_ready else R.string.srv_starting), st.device)
                } else state.statusError ?: stringResource(R.string.srv_checking),
                style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
            )
            Text(stringResource(if (vpn) R.string.srv_vpn_on else R.string.srv_vpn_off), style = MaterialTheme.typography.titleSmall, color = if (vpn) Jarvis.Text else Jarvis.Warn)
            Text(
                stringResource(if (vpn) R.string.srv_vpn_on_sub else R.string.srv_vpn_off_sub),
                style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
            )
            Text(stringResource(if (state.connected) R.string.srv_live_on else R.string.srv_live_off), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
            Text(
                stringResource(
                    R.string.srv_last_sync,
                    state.lastSync?.let { DateUtils.getRelativeTimeSpanString(it).toString() } ?: stringResource(R.string.srv_never),
                ),
                style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted,
            )
            Text(stringResource(R.string.srv_url), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
            Text(io.github.jarvis.companion.data.ServerChange.hostLabel(state.serverUrl), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Pill(stringResource(R.string.srv_refresh), strong = true) { vpn = vpnActive(ctx); vm.refreshStatus() }
                if (!vpn) Pill(stringResource(R.string.srv_open_tailscale)) { openTailscale(ctx) }
                Pill(stringResource(R.string.srv_repair)) {
                    scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setPrompt(prompt).setBeepEnabled(false).setOrientationLocked(false))
                }
                Pill(stringResource(R.string.srv_change)) { changeServer = true }
                Pill(stringResource(R.string.srv_unpair)) { confirmUnpair = true }
            }
        }
    }

    if (changeServer) ChangeServerDialog(vm, onRepair = {
        scanner.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setPrompt(prompt).setBeepEnabled(false).setOrientationLocked(false))
    }) { changeServer = false }

    if (confirmUnpair) {
        AlertDialog(
            onDismissRequest = { confirmUnpair = false },
            title = { Text(stringResource(R.string.srv_unpair_title)) },
            text = {
                val n = vm.waiting()
                Text(stringResource(R.string.srv_unpair_text) + if (n > 0) "\n\n" + stringResource(R.string.srv_unpair_waiting, n) else "")
            },
            confirmButton = { TextButton(onClick = { confirmUnpair = false; vm.unpair() }) { Text(stringResource(R.string.unpair)) } },
            dismissButton = { TextButton(onClick = { confirmUnpair = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

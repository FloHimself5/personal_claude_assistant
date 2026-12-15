package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.ServerReach
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private const val PING_EVERY_MS = 10_000L

/** Slim "Jarvis server not reachable - last seen HH:MM - Retry" pill: VPN is fine, `/healthz` does not answer. */
@Composable
fun ServerDownBanner(vm: AppViewModel, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val state by vm.state.collectAsStateWithLifecycle()
    var failingSince by remember { mutableStateOf<Long?>(null) }
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    val scope = rememberCoroutineScope()
    val vpn = vpnActive(ctx)
    suspend fun ping() {
        val ok = vm.pingServer()
        now = System.currentTimeMillis()
        failingSince = ServerReach.track(failingSince, ok, now)
    }
    // only probe while the live link is down; a connected link means the server is fine
    LaunchedEffect(state.paired, state.connected, vpn) {
        failingSince = null
        while (state.paired && !state.connected && vpn) {
            ping()
            delay(PING_EVERY_MS)
        }
    }
    if (!ServerReach.show(state.paired, state.connected, vpn, failingSince, now)) return
    val seen = state.lastSync?.let { android.text.format.DateFormat.getTimeFormat(ctx).format(java.util.Date(it)) }
    Row(
        modifier.clip(RoundedCornerShape(50)).background(Jarvis.Panel).padding(start = 14.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            stringResource(R.string.server_down_banner) + (seen?.let { " \u00b7 " + stringResource(R.string.server_down_last_seen, it) } ?: ""),
            color = Jarvis.Warn, style = androidx.compose.material3.MaterialTheme.typography.labelLarge,
        )
        TextButton(onClick = { vm.retryConnection(); scope.launch { ping() } }) { Text(stringResource(R.string.server_down_retry)) }
    }
}

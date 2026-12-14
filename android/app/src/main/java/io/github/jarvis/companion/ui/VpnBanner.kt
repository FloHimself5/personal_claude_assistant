package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.VpnHint
import kotlinx.coroutines.delay

private const val GRACE_MS = 4000L

/** "Jarvis needs Tailscale · Open": shown when the server link is down and no VPN is active; tapping opens Tailscale. */
@Composable
fun VpnBanner(vm: AppViewModel, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val state by vm.state.collectAsStateWithLifecycle()
    var vpn by remember { mutableStateOf(vpnActive(ctx)) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vpn = vpnActive(ctx) }
    val wanted = VpnHint.show(state.paired, state.connected, vpn)
    // a short grace period, so the app start / a quick reconnect doesn't flash the banner
    var ready by remember { mutableStateOf(false) }
    LaunchedEffect(wanted) {
        ready = false
        if (wanted) { delay(GRACE_MS); ready = true }
    }
    if (!wanted || !ready) return
    Row(
        modifier.clip(RoundedCornerShape(50)).background(Jarvis.Panel).clickable { openTailscale(ctx) }
            .padding(horizontal = 14.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) { Text(stringResource(R.string.vpn_banner), color = Jarvis.Warn, style = androidx.compose.material3.MaterialTheme.typography.labelLarge) }
}

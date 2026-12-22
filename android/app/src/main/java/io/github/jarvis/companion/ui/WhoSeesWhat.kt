package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.PrivacyArea
import io.github.jarvis.companion.data.PrivacyPage

/**
 * "Who sees what": per area what the other person sees and what lies on the computer. A full-screen dialog, so the
 * Us screen, Settings and the onboarding can open it without a place of its own in the navigation.
 */
@Composable
fun WhoSeesWhat(load: suspend (lang: String) -> PrivacyPage, onClose: () -> Unit) {
    val lang = AppLocale.current(LocalContext.current)
    var page by remember { mutableStateOf<PrivacyPage?>(null) }
    var failed by remember { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    LaunchedEffect(attempt) {
        failed = false
        try {
            page = load(lang)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (_: Exception) {
            failed = true
        }
    }
    Dialog(onClose, DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(Jarvis.BgBottom).systemBarsPadding()) {
            Row(Modifier.fillMaxWidth().padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.back), tint = Jarvis.Accent) }
                Text(stringResource(R.string.wsw_title), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            }
            val p = page
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (p == null) {
                    item {
                        Text(stringResource(if (failed) R.string.wsw_failed else R.string.ui_loading), color = Jarvis.TextMuted)
                        if (failed) Pill(stringResource(R.string.wsw_retry), Modifier.padding(top = 8.dp)) { attempt++ }
                    }
                } else {
                    items(p.notes.take(1)) { Text(it, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium) }
                    items(p.areas, key = { it.key }) { AreaCard(it, p) }
                    items(p.notes.drop(1)) { Text(it, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
}

@Composable
private fun AreaCard(a: PrivacyArea, p: PrivacyPage) {
    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(a.title, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
            val (label, color) = when (a.state) {
                "shared" -> R.string.wsw_shared to Jarvis.Accent
                "partly" -> R.string.wsw_partly to Jarvis.Warn
                "off" -> R.string.wsw_off to Jarvis.TextMuted
                else -> R.string.wsw_private to Jarvis.Ok
            }
            Text(stringResource(label), style = Jarvis.Label, color = color)
        }
        if (a.state == "off") return@GlassCard
        MonoLabel(p.partner?.let { stringResource(R.string.wsw_sees, it) } ?: stringResource(R.string.wsw_others), Modifier.padding(top = 6.dp))
        Text(a.others, style = MaterialTheme.typography.bodySmall, color = Jarvis.Text)
        val admin = p.admin?.takeIf { !p.youAreAdmin }
        MonoLabel(if (admin != null) stringResource(R.string.wsw_stored_admin, admin) else stringResource(R.string.wsw_stored), Modifier.padding(top = 6.dp))
        Text(a.stored, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    }
}

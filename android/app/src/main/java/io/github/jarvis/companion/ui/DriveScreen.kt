package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.clickable
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.jarvis.companion.R
import io.github.jarvis.companion.car.DriveAction
import io.github.jarvis.companion.car.DriveMode

/** Fullscreen big-button screen while the car is connected: Talk, Navigate home, Next appointment route, Read last message. */
@Composable
fun DriveScreen(vm: AppViewModel) {
    val close = { DriveMode.screen = false }
    val ctx = androidx.compose.ui.platform.LocalContext.current
    fun go(a: DriveAction) {
        val p = a.promptRes?.let { ctx.getString(it) } ?: a.prompt
        if (p == null) vm.launch(Launch.VOICE) else vm.send(p)
    }
    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(Jarvis.BgBottom).statusBarsPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.drive_title), Modifier.weight(1f), style = MaterialTheme.typography.headlineMedium, color = Jarvis.Text)
                TextButton(onClick = close) { Text(stringResource(R.string.drive_close), color = Jarvis.TextMuted) }
            }
            listOf(
                DriveAction.TALK to R.string.drive_talk,
                DriveAction.NAVIGATE_HOME to R.string.drive_home,
                DriveAction.NEXT_ROUTE to R.string.drive_next,
                DriveAction.READ_LAST to R.string.drive_read,
            ).forEach { (a, label) ->
                Column(
                    Modifier
                        .fillMaxWidth()
                        .weight(1f)
                        .glass(Jarvis.Card, border = Jarvis.Border, fill = if (a == DriveAction.TALK) Jarvis.SurfaceStrong else Jarvis.Surface)
                        .clickable { go(a) }
                        .padding(16.dp),
                    verticalArrangement = Arrangement.Center,
                ) {
                    Text(stringResource(label), Modifier.fillMaxWidth(), style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text, textAlign = TextAlign.Center)
                }
            }
        }
    }
}

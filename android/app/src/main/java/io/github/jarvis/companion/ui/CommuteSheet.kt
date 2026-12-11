package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.widget.CommuteFormat
import java.time.LocalTime

/** The way to work right now (`GET /commute`): car with traffic and leave-by, next trains with delays. */
@Composable
fun CommuteSheet(c: ToolSheetsController, onDismiss: () -> Unit) {
    val ui by c.commute.collectAsStateWithLifecycle()
    val strings = LocalContext.current.appStrings()
    LaunchedEffect(Unit) { c.refreshCommute() }
    val nowHm = LocalTime.now().let { "%02d:%02d".format(it.hour, it.minute) }
    ToolSheetFrame(stringResource(R.string.tool_commute_name), onDismiss) {
        ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        val d = ui.data
        when {
            d == null -> if (ui.error == null) Text(stringResource(R.string.ui_home_loading), color = Jarvis.TextMuted)
            !d.active || (d.car == null && d.trains.isEmpty()) ->
                Text(stringResource(R.string.ts_commute_idle), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            else -> {
                Text(d.label, style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                d.recommendation?.let { Text(it, Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
                d.car?.let { car ->
                    MonoLabel(stringResource(R.string.ts_commute_car), Modifier.padding(top = 12.dp))
                    GlassCard(Modifier.fillMaxWidth().padding(top = 4.dp), padding = 12.dp) {
                        Text(CommuteFormat.carLine(car, strings) + " · " + stringResource(R.string.ts_commute_km, car.km), color = Jarvis.Text, style = MaterialTheme.typography.titleSmall)
                        CommuteFormat.leaveChip(car, strings)?.let { Text(it, color = Jarvis.Accent, style = MaterialTheme.typography.bodySmall) }
                    }
                }
                if (d.trains.isNotEmpty()) {
                    MonoLabel(stringResource(R.string.ts_commute_trains), Modifier.padding(top = 12.dp))
                    val next = CommuteFormat.nextTrain(d.trains, nowHm)
                    d.trains.forEach { t ->
                        val (chip, late) = CommuteFormat.trainChip(t, strings)
                        Row(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                CommuteFormat.trainLine(t), Modifier.weight(1f),
                                color = if (t == next) Jarvis.Text else Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium,
                            )
                            Text(chip, color = if (late) Jarvis.Warn else Jarvis.Ok, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }
        Pill(stringResource(R.string.ts_refresh), Modifier.padding(top = 12.dp), enabled = !ui.loading) { c.refreshCommute(force = true) }
    }
}

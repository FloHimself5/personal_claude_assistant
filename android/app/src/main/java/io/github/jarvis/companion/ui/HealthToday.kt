package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.HealthSummaryLogic as L

/** The Health page's Today tab: sleep, steps, resting heart rate and weight as native cards (cached offline). */
@Composable
fun HealthTodayTab(controller: HealthSummaryController, serverEnabled: Boolean?) {
    val ui by controller.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { controller.refresh() }
    val s = ui.summary
    val muted = MaterialTheme.typography.bodySmall
    AsOfMarker(ui.asOf, ui.stale)
    if (serverEnabled == false || s?.enabled == false) {
        Text(stringResource(R.string.hs_off), style = muted, color = Jarvis.TextMuted, modifier = Modifier.padding(16.dp))
        return
    }
    if (s == null || !s.hasData) {
        Text(stringResource(R.string.hs_no_data), style = muted, color = Jarvis.TextMuted, modifier = Modifier.padding(16.dp))
        return
    }
    s.sleep?.let {
        MetricCard(R.string.hs_sleep, L.duration(it.lastMin), stringResource(R.string.hs_sleep_line, L.duration(it.avg7Min)), it.asOf)
    }
    s.steps?.let {
        MetricCard(R.string.hs_steps, L.count(it.today ?: it.latest), stringResource(R.string.hs_steps_line, L.count(it.avg7), L.count(it.avg30)), it.asOf)
    }
    s.restingHr?.let {
        MetricCard(R.string.hs_resting_hr, "${it.latest} bpm", stringResource(R.string.hs_hr_line, it.trend7.joinToString(" "), it.avg7?.let { a -> "%.0f".format(a) } ?: "-"), it.asOf)
    }
    s.weight?.let {
        val n = "-"
        MetricCard(
            R.string.hs_weight, "%.1f kg".format(java.util.Locale.ROOT, it.latestKg),
            stringResource(R.string.hs_weight_line, it.change7Kg?.let(L::signed) ?: n, it.change30Kg?.let(L::signed) ?: n), it.asOf,
        )
    }
}

@Composable
private fun MetricCard(title: Int, value: String, line: String, asOf: String) {
    GlassCard(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
        Column {
            Text(stringResource(title), style = MaterialTheme.typography.titleSmall, color = Jarvis.TextMuted)
            Text(value, style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text)
            Text(line, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            Text(stringResource(R.string.hs_as_of, asOf), style = MaterialTheme.typography.labelSmall, color = Jarvis.TextMuted)
        }
    }
}

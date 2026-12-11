package io.github.jarvis.companion.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.NowInput
import io.github.jarvis.companion.data.NowStrip
import io.github.jarvis.companion.data.SuggestionInput
import io.github.jarvis.companion.data.Suggestions
import io.github.jarvis.companion.location.LocationSettings
import java.time.LocalTime

/** Up to three contextual chips above the input bar (time, place, leave-by); nothing at all when none is relevant. */
@Composable
fun SuggestionRow(host: CommandHost, vm: AppViewModel) {
    val ctx = LocalContext.current
    val now = rememberWallClock()
    val live = rememberLiveLeave()
    val today by vm.today.state.collectAsStateWithLifecycle()
    val inside = LocationSettings.get(ctx).state.collectAsState().value.inside
    val leaveAt = NowStrip.leaveAt(NowInput(liveLeaveAt = live?.departAt, today = today.data?.items.orEmpty(), nowMs = now, hour = 0))
    val chips = Suggestions.select(SuggestionInput(LocalTime.now().hour, inside, leaveAt, host.features))
    if (chips.isEmpty()) return
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        chips.forEach { s -> Pill(stringResource(s.labelRes)) { host.run(s, ctx) } }
    }
}

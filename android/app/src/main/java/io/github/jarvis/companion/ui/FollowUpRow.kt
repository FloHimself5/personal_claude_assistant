package io.github.jarvis.companion.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.data.FollowUps

/** Quick replies under Jarvis' last answer ("Yes", "No", "Tell me more"); they vanish once you answer. */
@Composable
fun FollowUpRow(state: UiState, vm: AppViewModel) {
    val chips = FollowUps.select(state.messages.lastOrNull(), state.typing)
    if (chips.isEmpty()) return
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        chips.forEach { c ->
            val text = stringResource(c.textRes)
            Pill(text) { vm.send(text) }
        }
    }
}

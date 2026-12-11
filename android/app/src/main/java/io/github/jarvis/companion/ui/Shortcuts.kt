package io.github.jarvis.companion.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.QuickAction
import io.github.jarvis.companion.data.QuickActions
import io.github.jarvis.companion.ui.tools.PinnedRow
import io.github.jarvis.companion.ui.tools.Tool
import io.github.jarvis.companion.ui.tools.ToolPinStore

/** The Jarvis tab's shortcuts, below the orb: the quick chips, then the pinned tools and "All tools". */
@Composable
fun ShortcutsSection(
    features: Map<String, Boolean>,
    pins: ToolPinStore,
    onTool: (Tool) -> Unit,
    onAllTools: () -> Unit,
    onSend: (String) -> Unit,
    onPrefill: (String) -> Unit,
    modifier: Modifier = Modifier,
    showLabel: Boolean = true,
) {
    val strings = LocalContext.current.appStrings()
    Column(modifier.fillMaxWidth()) {
        if (showLabel) MonoLabel(stringResource(R.string.jt_shortcuts), Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            QuickActions.DEFAULT.forEach { q ->
                Pill(stringResource(q.labelRes)) {
                    when (q.kind) {
                        QuickAction.Kind.SEND -> onSend(q.text(strings))
                        QuickAction.Kind.PREFILL -> onPrefill(q.text(strings))
                    }
                }
            }
        }
        PinnedRow(features, pins, onTool, onAllTools)
    }
}

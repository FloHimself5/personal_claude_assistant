package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic

/** The action inbox: every open decision with its own buttons; "Nothing waiting" when it is empty. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun InboxScreen(inbox: InboxController, onOpen: (String) -> Unit, modifier: Modifier = Modifier) {
    val ui by inbox.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { inbox.refresh() }
    PullToRefreshBox(isRefreshing = ui.loading, onRefresh = inbox::refresh, modifier = modifier.fillMaxSize()) {
        if (ui.loaded && ui.items.isEmpty()) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text(stringResource(R.string.inbox_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyLarge)
            }
        } else {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                items(ui.items, key = { it.id }) { item -> InboxCard(item, inbox, onOpen) }
            }
        }
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun InboxCard(item: InboxItem, inbox: InboxController, onOpen: (String) -> Unit) {
    val target = InboxLogic.target(item.open)
    GlassCard(Modifier.fillMaxWidth(), padding = 14.dp, onClick = target?.let { t -> { onOpen(t) } }) {
        MonoLabel(stringResource(InboxLogic.kindRes(item.kind)))
        Text(item.title, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
        if (item.body.isNotBlank()) Text(item.body, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 6)
        androidx.compose.foundation.layout.FlowRow(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item.actions.forEach { a -> Pill(a.label, strong = true) { inbox.act(item, a) } }
            if (item.kind == "digest") Pill(stringResource(R.string.inbox_mark_read)) { inbox.read(item) }
            if (item.actions.isEmpty() && item.kind != "digest" && target != null) Pill(stringResource(R.string.inbox_open), strong = true) { onOpen(target) }
        }
    }
}

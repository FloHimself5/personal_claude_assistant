package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R

/**
 * The Inbox tab: one switch between "Needs you" (the single list of open items) and "Jarvis did" (the autonomy feed,
 * which also lists what you answered). [did] is null when the server has no autonomy: the tab then is just the list.
 */
@Composable
fun InboxHost(inbox: InboxController, did: AutonomyController?, onOpen: (String) -> Unit, modifier: Modifier = Modifier) {
    val ui by inbox.state.collectAsStateWithLifecycle()
    Column(modifier.fillMaxSize()) {
        if (did != null) {
            Row(Modifier.padding(start = 16.dp, end = 16.dp, top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                val n = ui.count
                Chip(stringResource(R.string.inbox_tab_needs) + if (n > 0) " ($n)" else "", !ui.showDid) { inbox.showDid(false) }
                Chip(stringResource(R.string.inbox_tab_did), ui.showDid) { inbox.showDid(true) }
            }
        }
        if (did != null && ui.showDid) AutonomyScreen(did, Modifier.weight(1f)) else InboxScreen(inbox, onOpen, Modifier.weight(1f))
    }
}

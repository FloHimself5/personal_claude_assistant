package io.github.jarvis.companion.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Email
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle

@Composable
fun CompanionApp(vm: AppViewModel) {
    val state by vm.state.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableIntStateOf(0) }
    val snackbar = remember { SnackbarHostState() }
    val server = state.serverUrl
    val homeOn = state.status?.features?.get("home") == true
    val dashboard = if (state.paired && server != null) rememberDashboardHost(vm, server) else null
    BackHandler(enabled = tab == 1 && dashboard?.canGoBack == true) { dashboard?.web?.goBack() }

    LaunchedEffect(state.openMessageId) {
        if (state.openMessageId != null) tab = 0
    }
    LaunchedEffect(state.launch) {
        if (state.launch != null) tab = 0
    }
    BackHandler(enabled = state.viewer != null) { vm.closeViewer() }

    LaunchedEffect(state.error) {
        state.error?.let {
            snackbar.showSnackbar(it)
            vm.dismissError()
        }
    }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        bottomBar = {
            if (state.paired) {
                NavigationBar {
                    NavigationBarItem(tab == 0, { tab = 0 }, { Icon(Icons.Default.Email, null) }, label = { Text("Chat") })
                    if (homeOn) {
                        NavigationBarItem(tab == 3, { tab = 3 }, { Icon(Icons.Default.Home, null) }, label = { Text("Home") })
                    }
                    NavigationBarItem(tab == 1, { tab = 1 }, { Icon(Icons.AutoMirrored.Filled.List, null) }, label = { Text("Dashboard") })
                    NavigationBarItem(tab == 2, { tab = 2 }, { Icon(Icons.Default.Info, null) }, label = { Text("Status") })
                }
            }
        },
    ) { padding ->
        val mod = Modifier.padding(padding)
        when {
            !state.paired -> PairScreen(state, vm, mod)
            tab == 0 -> ChatScreen(state, vm, mod)
            tab == 1 && dashboard != null -> DashboardScreen(dashboard, mod)
            tab == 3 && homeOn -> HomeScreen(vm.home, mod)
            else -> StatusScreen(
                state, vm, mod,
                onViewTrends = dashboard?.let { host -> { host.open("/health-data"); tab = 1 } },
            )
        }
        state.viewer?.let { FileViewer(it, vm) }
        state.share?.let { ShareSheet(it, state.upload, vm) }
    }
}

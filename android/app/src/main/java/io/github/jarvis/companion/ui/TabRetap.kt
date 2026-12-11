package io.github.jarvis.companion.ui

import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf

/** Re-tapping the active bottom tab: [tab] says which one, [count] changes on every re-tap so each screen reacts once. */
class TabRetap {
    var tab by mutableStateOf<String?>(null)
        private set
    var count by mutableIntStateOf(0)
        private set

    fun fire(tabId: String) {
        tab = tabId
        count++
    }
}

val LocalTabRetap = staticCompositionLocalOf { TabRetap() }

/** The tab a screen is shown in (set by the pager page), so a screen only reacts to its own tab's re-tap. */
val LocalTabId = staticCompositionLocalOf<String?> { null }

/** Runs [action] (scroll to top) when the user re-taps this screen's tab. Does nothing on first composition. */
@Composable
fun OnTabRetap(action: suspend () -> Unit) {
    val retap = LocalTabRetap.current
    val id = LocalTabId.current
    val current by rememberUpdatedState(action)
    val seen = remember { intArrayOf(retap.count) }
    LaunchedEffect(retap.count) {
        if (retap.count != seen[0]) {
            seen[0] = retap.count
            if (id != null && retap.tab == id) current()
        }
    }
}

@Composable
fun ScrollToTopOnRetap(state: LazyListState) = OnTabRetap { state.animateScrollToItem(0) }

@Composable
fun ScrollToTopOnRetap(state: ScrollState) = OnTabRetap { state.animateScrollTo(0) }

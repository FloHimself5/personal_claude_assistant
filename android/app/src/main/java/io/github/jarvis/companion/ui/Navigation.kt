package io.github.jarvis.companion.ui

import androidx.activity.compose.BackHandler
import androidx.activity.compose.PredictiveBackHandler
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import kotlinx.coroutines.CancellationException

/** Result of tapping a bottom-bar tab: which tab and More sub-page are showing afterwards. */
data class NavState(val tab: String, val page: String?) {
    /** What is on screen: the More sub-page when one is open, else the tab ([page] is only remembered on other tabs). */
    val place: String get() = if (tab == Sections.MORE) page ?: Sections.MORE else tab
}

object Navigation {
    /** Tapping the active More tab pops the open sub-page to the More list; other taps keep the remembered sub-page. */
    fun onTabTap(current: NavState, tapped: String): NavState =
        if (tapped == Sections.MORE && current.tab == Sections.MORE) NavState(Sections.MORE, null)
        else current.copy(tab = tapped)

    /** A tap on the already active tab scrolls it to the top; on a More sub-page the same tap pops to the More list instead. */
    fun retapScrolls(current: NavState, tapped: String): Boolean =
        tapped == current.tab && !(tapped == Sections.MORE && current.page != null)

    /** The pager may be swiped unless the viewer is open or a child (map, WebView, scrubber) holds a pointer. */
    fun pagerSwipeEnabled(viewerOpen: Boolean, holds: Int): Boolean = !viewerOpen && holds <= 0
}

/** Counts pointers currently held inside areas that need horizontal gestures; the pager is locked while > 0. */
object SwipeGate {
    var holds by mutableIntStateOf(0)
        private set

    fun hold() { holds++ }
    fun release() { if (holds > 0) holds-- }
}

/** Marks an area (map, WebView, chart, stepper) as owning horizontal drags: the tab pager stays put while a finger is down. Never consumes. */
fun Modifier.blocksPagerSwipe(): Modifier = pointerInput(Unit) {
    awaitEachGesture {
        awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
        SwipeGate.hold()
        try {
            do {
                val e = awaitPointerEvent(PointerEventPass.Initial)
            } while (e.changes.any { it.pressed })
        } finally {
            SwipeGate.release()
        }
    }
}

/**
 * How often each place was opened anew; the number belongs to the key of the page's saved state. A page opened anew starts
 * at its top, going back to one finds it as it was left. Saved with the page's own state: a turned phone finds it again.
 */
@Composable
fun rememberVisits(nav: NavStack): Map<String, Int> {
    val visits = rememberSaveable { HashMap<String, Int>() }
    var before by rememberSaveable { mutableStateOf(emptyList<String>()) }
    return remember(nav.places) {
        val place = nav.here.place
        if (place !in before) visits[place] = (visits[place] ?: 0) + 1
        before = ArrayList(nav.places.map { it.place })
        HashMap(visits)
    }
}

/** Whether the page is the one on screen: the classic layout keeps the neighbours of a tab alive beside it. */
val LocalPageActive = compositionLocalOf { true }

/** Back inside a page (a detail, a folder, an open search); silent while the page is only a hidden neighbour. */
@Composable
fun PageBackHandler(enabled: Boolean, onBack: () -> Unit) = BackHandler(enabled && LocalPageActive.current, onBack)

/** Predictive back for a More sub-page: returns (progress 0..1, swipe edge) so the page can slide while the gesture runs. */
@Composable
fun SubPageBackHandler(enabled: Boolean, onBack: () -> Unit): Pair<Float, Int> {
    var progress by remember { mutableFloatStateOf(0f) }
    var edge by remember { mutableIntStateOf(0) }
    val current by rememberUpdatedState(onBack)
    PredictiveBackHandler(enabled) { events ->
        try {
            events.collect { progress = it.progress; edge = it.swipeEdge }
            current()
        } catch (e: CancellationException) {
            throw e
        } finally {
            progress = 0f
        }
    }
    return progress to edge
}

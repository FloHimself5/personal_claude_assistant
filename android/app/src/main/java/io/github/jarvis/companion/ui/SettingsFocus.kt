package io.github.jarvis.companion.ui

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

/** One request to show a settings section: `<page>/<section>` as in `jarvis://open/notifications/quiet`. */
class FocusRequest(val key: String)

/** Holds the latest deep-link request; the matching [SettingsAnchor] scrolls to itself, flashes, and consumes it. */
class SettingsFocus {
    var request by mutableStateOf<FocusRequest?>(null)
        private set

    fun ask(page: String, section: String?) {
        request = section?.takeIf { it.isNotBlank() }?.let { FocusRequest("$page/$it") }
    }

    fun consume(r: FocusRequest) {
        if (request === r) request = null
    }

    companion object {
        /** Pure helper (unit tested): does [request] aim at the anchor [key]? */
        fun matches(request: String?, key: String) = request != null && request == key
    }
}

val LocalSettingsFocus = staticCompositionLocalOf { SettingsFocus() }

/**
 * Marks a settings section (`<page>/<section>`). When a deep link names it, the page scrolls here and the section
 * is highlighted for a moment.
 */
@Composable
fun SettingsAnchor(key: String, content: @Composable () -> Unit) {
    val focus = LocalSettingsFocus.current
    val requester = remember { BringIntoViewRequester() }
    var flash by remember { mutableStateOf(false) }
    val req = focus.request
    LaunchedEffect(req) {
        if (req != null && SettingsFocus.matches(req.key, key)) {
            delay(300) // the page is still laying out
            requester.bringIntoView()
            flash = true
            delay(1600)
            flash = false
            focus.consume(req)
        }
    }
    val alpha by animateFloatAsState(if (flash) 0.18f else 0f, tween(400), label = "focus")
    // Column, not Box: sections emit several children (TrainingSection) that must stack vertically.
    Column(Modifier.bringIntoViewRequester(requester).background(Jarvis.Accent.copy(alpha = alpha), RoundedCornerShape(12.dp))) { content() }
}

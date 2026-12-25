package io.github.jarvis.companion.ui

import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.platform.LocalContext
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.OfflineLogic
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Something just removed that can still be taken back. The removal waits in the outbox for [OfflineLogic.UNDO_MS], on
 * disk: leaving the page or losing the app does not cancel it, and [undo] simply takes it out again.
 */
class Undo(val count: Int = 1, val undo: () -> Unit)

/** Shows "[message] · Undo" for each entry of [undos] a little shorter than the removal waits; a new one replaces the last. */
@Composable
fun UndoBar(undos: Flow<Undo>, host: SnackbarHostState, message: (android.content.res.Resources, Undo) -> String) {
    val ctx = LocalContext.current
    LaunchedEffect(undos) {
        undos.collectLatest { u ->
            val r = withTimeoutOrNull(OfflineLogic.UNDO_MS - 1_000) {
                host.showSnackbar(message(ctx.resources, u), ctx.getString(R.string.lists_undo), duration = SnackbarDuration.Indefinite)
            }
            if (r == SnackbarResult.ActionPerformed) u.undo()
        }
    }
}

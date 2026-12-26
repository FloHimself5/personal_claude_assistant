package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.Fridge
import io.github.jarvis.companion.data.FridgeRow
import io.github.jarvis.companion.data.FridgeTone
import io.github.jarvis.companion.data.Strings
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

data class FridgeUi(
    /** null: not probed yet; false: older server without `/kitchen/fridge` (the view stays hidden). */
    val available: Boolean? = null,
    val open: Boolean = false,
    val rows: List<FridgeRow> = emptyList(),
    val busy: Boolean = false,
    val error: String? = null,
    /** The last "thrown away" result, offered as Undo in a snackbar. */
    val undo: JSONObject? = null,
    val undoText: String? = null,
)

/** Kitchen → Fridge: what to eat soon, with Ate some / Used up / Thrown away per row. */
class FridgeController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val str: Strings,
    private val onChanged: () -> Unit,
) {
    private val _state = MutableStateFlow(FridgeUi())
    val state: StateFlow<FridgeUi> = _state

    fun probe() = load()
    fun open() { _state.update { it.copy(open = true) }; load() }
    fun close() = _state.update { it.copy(open = false, undo = null, undoText = null) }
    fun undoShown() = _state.update { it.copy(undo = null, undoText = null) }

    private fun load() {
        val a = api() ?: return
        scope.launch {
            runCatching { a.kitchenFridge() }
                .onSuccess { rows -> _state.update { it.copy(available = rows != null, rows = rows ?: emptyList(), error = null) } }
                .onFailure { e -> _state.update { it.copy(error = e.message) } }
        }
    }

    /** Counts this phone's own actions: a list asked for before one of them is older than its answer. */
    private var acts = 0

    /** The open list again, without error text (the other person changed the stock). */
    suspend fun reloadQuietly() {
        val a = api() ?: return
        if (!_state.value.open || _state.value.busy) return // the action's answer is the new list
        val before = acts
        val rows = runCatching { a.kitchenFridge() }.getOrNull() ?: return
        if (acts == before) _state.update { it.copy(rows = rows) }
    }

    fun act(row: FridgeRow, action: String) {
        val a = api() ?: return
        acts++
        _state.update { it.copy(busy = true) }
        scope.launch {
            runCatching { a.kitchenFridgeAction(row.id, action) }
                .onSuccess { (done, rows) ->
                    _state.update {
                        it.copy(
                            busy = false, rows = rows, error = null,
                            undo = if (action == "thrown") done else null,
                            undoText = if (action == "thrown" && done != null) str.get(R.string.fridge_thrown_msg, row.product) else null,
                        )
                    }
                    onChanged()
                }
                .onFailure { e -> _state.update { it.copy(busy = false, error = e.message) }; load() }
        }
    }

    fun undo(done: JSONObject) {
        val a = api() ?: return
        acts++
        scope.launch {
            runCatching { a.kitchenFridgeUndo(done) }
                .onSuccess { rows -> _state.update { it.copy(rows = rows) }; onChanged() }
                .onFailure { e -> _state.update { it.copy(error = e.message) } }
        }
    }
}

@Composable
fun fridgeToneColor(tone: FridgeTone): Color = when (tone) {
    FridgeTone.Expired -> Jarvis.Error
    FridgeTone.Soon -> Jarvis.Warn
    FridgeTone.Fine -> Jarvis.Ok
    FridgeTone.Undated -> Jarvis.TextMuted
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FridgeSheet(c: FridgeController) {
    val ui by c.state.collectAsStateWithLifecycle()
    if (!ui.open) return
    val snackbar = remember { SnackbarHostState() }
    val undoLabel = stringResource(R.string.lists_undo)
    LaunchedEffect(ui.undo) {
        val done = ui.undo ?: return@LaunchedEffect
        val text = ui.undoText ?: return@LaunchedEffect
        c.undoShown()
        if (snackbar.showSnackbar(text, actionLabel = undoLabel, duration = SnackbarDuration.Short) == SnackbarResult.ActionPerformed) c.undo(done)
    }
    ModalBottomSheet(onDismissRequest = c::close, containerColor = Jarvis.Panel) {
        Box {
            Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                MonoLabel(stringResource(R.string.fridge_title))
                ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                if (ui.rows.isEmpty()) Text(stringResource(R.string.fridge_empty), Modifier.padding(vertical = 16.dp), color = Jarvis.TextMuted)
                LazyColumn(Modifier.heightIn(max = 560.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(ui.rows, key = { it.id }) { r -> FridgeRowCard(r, ui.busy, c) }
                }
            }
            SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = io.github.jarvis.companion.ui.front.LocalOrbSpace.current))
        }
    }
}

@Composable
private fun FridgeRowCard(r: FridgeRow, busy: Boolean, c: FridgeController) {
    val tone = Fridge.tone(r.daysLeft)
    val tint = fridgeToneColor(tone)
    val label = when {
        r.daysLeft == null -> stringResource(R.string.fridge_no_date)
        r.daysLeft < 0 -> stringResource(R.string.fridge_expired)
        r.daysLeft == 0 -> stringResource(R.string.fridge_today)
        r.daysLeft == 1 -> stringResource(R.string.fridge_tomorrow)
        else -> stringResource(R.string.fridge_days, r.daysLeft)
    }
    GlassCard(Modifier.fillMaxWidth(), padding = 10.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(Fridge.rowLabel(r), Modifier.weight(1f), color = Jarvis.Text, maxLines = 1)
            Text(
                label,
                Modifier.background(tint.copy(alpha = 0.18f), RoundedCornerShape(10.dp)).padding(horizontal = 8.dp, vertical = 2.dp),
                color = tint,
                style = MaterialTheme.typography.labelSmall,
            )
        }
        Row(Modifier.padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Pill(stringResource(R.string.fridge_ate), strong = true, enabled = !busy) { c.act(r, "ate") }
            Pill(stringResource(R.string.fridge_used_up), enabled = !busy) { c.act(r, "used_up") }
            Pill(stringResource(R.string.fridge_thrown), enabled = !busy) { c.act(r, "thrown") }
        }
    }
}

package io.github.jarvis.companion.ui

import io.github.jarvis.companion.ui.kit.rememberDiscardAsk
import io.github.jarvis.companion.ui.kit.FormSheet
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.kit.ModalBottomSheet
import io.github.jarvis.companion.ui.kit.SnackbarHost

/** The native sheets that Apps tools open instead of sending a chat message. */
enum class ToolSheet(val id: String) {
    TODOS("todos"), COMMUTE("commute"), MESSAGES("messages"), BRIEFING("briefing");

    companion object {
        fun of(id: String?): ToolSheet? = entries.firstOrNull { it.id == id }
    }
}

/** The shared look of the tool sheets: a mono title above scrollable content; [typed] = words not sent yet, asked about before they are lost. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ToolSheetFrame(title: String, onDismiss: () -> Unit, snackbar: SnackbarHostState? = null, typed: String = "", content: @Composable ColumnScope.() -> Unit) {
    val leave = rememberDiscardAsk(typed.isNotBlank(), onDismiss)
    FormSheet(typed.isNotBlank(), leave, onDismiss) {
        Box {
            Column(
                Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 16.dp).navigationBarsPadding().imePadding(),
            ) {
                MonoLabel(title, Modifier.padding(bottom = 8.dp), color = Jarvis.Accent)
                content()
            }
            snackbar?.let { SnackbarHost(it, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().imePadding()) }
        }
    }
}

/** The sheet named [sheet]; [onRunBriefing] re-runs the briefing in the chat (costs a run), so it is only offered on request. */
@Composable
fun ToolSheetHost(sheet: ToolSheet?, vm: AppViewModel, onRunBriefing: () -> Unit, onDismiss: () -> Unit) {
    when (sheet) {
        ToolSheet.TODOS -> TodosSheet(vm.toolSheets, onDismiss)
        ToolSheet.COMMUTE -> CommuteSheet(vm.toolSheets, onDismiss)
        ToolSheet.MESSAGES -> MessagesSheet(vm.toolSheets, onDismiss)
        ToolSheet.BRIEFING -> BriefingSheet(vm.brief, { onDismiss(); onRunBriefing() }, onDismiss, onTick = vm.toolSheets::tick)
        null -> {}
    }
}

/** Today's cached briefing card (`GET /briefing/today`); "Run now" asks for a fresh one. */
@Composable
fun BriefingSheet(brief: BriefController, onRunNow: () -> Unit, onDismiss: () -> Unit, onTick: (Int) -> Unit = {}) {
    val ui by brief.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { brief.refresh() }
    ToolSheetFrame(stringResource(R.string.md_brief_title), onDismiss) {
        if (ui.hero == null) {
            Text(stringResource(R.string.ts_brief_empty), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
        } else {
            BriefSheetBody(brief, onTick)
        }
        Pill(stringResource(R.string.ts_brief_run), Modifier.padding(top = 12.dp), onClick = onRunNow)
    }
}

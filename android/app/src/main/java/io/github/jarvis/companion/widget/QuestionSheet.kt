package io.github.jarvis.companion.widget

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.InboxItem
import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.OrbCanvas
import io.github.jarvis.companion.ui.OrbState
import io.github.jarvis.companion.ui.markdownToAnnotated

/** The talk sheet while a question waits: its full text and its buttons. The orb asks Jarvis something back. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun QuestionSheet(
    ui: QuestionUi,
    onAnswer: (InboxItem, AnswerButton?, String?) -> Unit,
    onNext: () -> Unit,
    onRetry: () -> Unit,
    onTalk: () -> Unit,
    onOpenApp: () -> Unit,
    onClose: () -> Unit,
) {
    val item = ui.item
    val headline = if (ui.items.size > 1) stringResource(R.string.question_of, ui.at + 1, ui.items.size) else stringResource(R.string.talk_needs_you)
    SheetFrame(headline, onClose, warn = true, onOpenApp = onOpenApp) {
        val scroll = rememberScrollState()
        LaunchedEffect(item?.id) { scroll.scrollTo(0) }
        Column(
            Modifier.weight(1f, fill = false).fillMaxWidth().padding(end = 8.dp, top = 4.dp).verticalScroll(scroll),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            when {
                ui.loading -> Text(stringResource(R.string.talk_hint_busy), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyLarge)
                item != null -> {
                    Text(stringResource(InboxLogic.kindRes(item.kind)), color = Jarvis.TextMuted, style = MaterialTheme.typography.labelLarge)
                    Text(item.title, color = Jarvis.Text, style = MaterialTheme.typography.titleLarge)
                    if (item.body.isNotBlank()) {
                        val colors = MaterialTheme.colorScheme
                        val body = remember(item.body, colors) { markdownToAnnotated(item.body, colors.primary, colors.surfaceContainerHighest) }
                        Text(body, color = Jarvis.Text, style = MaterialTheme.typography.bodyLarge)
                    }
                }
            }
            ui.problem?.let { p ->
                val text = if (item == null && InboxLogic.keepsItem(p)) R.string.talk_err_offline else QuestionLogic.problemRes(p)
                Text(stringResource(text), Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = Jarvis.Warn, style = MaterialTheme.typography.bodyLarge)
            }
        }
        if (item != null) Buttons(item, ui, onAnswer)
        Row(
            Modifier.fillMaxWidth().padding(top = 8.dp, end = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
        ) {
            val talk = stringResource(R.string.w_talk)
            OrbCanvas(
                OrbState.NEEDS_YOU, 0f, diameter = 56.dp,
                modifier = Modifier.clip(CircleShape).clickable(onClick = onTalk).clearAndSetSemantics {
                    role = Role.Button
                    contentDescription = talk
                    onClick { onTalk(); true }
                },
            )
            Text(stringResource(R.string.question_ask_back), Modifier.weight(1f).clearAndSetSemantics { }, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
            if (item == null && !ui.loading) TalkButton(stringResource(R.string.talk_retry), onClick = onRetry)
            if (ui.items.size > 1) TalkButton(stringResource(R.string.question_next), onClick = onNext)
        }
    }
}

/** Outside the scrolling text, so an answer is never hidden below a long question. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Buttons(item: InboxItem, ui: QuestionUi, onAnswer: (InboxItem, AnswerButton?, String?) -> Unit) {
    if (ui.busy) {
        Text(stringResource(R.string.talk_sending), Modifier.heightIn(min = 48.dp).padding(top = 12.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyLarge)
        return
    }
    if (QuestionLogic.wantsText(item)) return AnswerField(item, onAnswer)
    FlowRow(
        Modifier.fillMaxWidth().padding(top = 8.dp, end = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        QuestionLogic.buttons(item).forEach { b ->
            TalkButton(b.label.ifBlank { stringResource(b.fallback) }, strong = b.strong) { onAnswer(item, b, null) }
        }
    }
}

@Composable
private fun AnswerField(item: InboxItem, onAnswer: (InboxItem, AnswerButton?, String?) -> Unit) {
    var text by rememberSaveable(item.id) { mutableStateOf("") }
    val ok = InboxLogic.canSendText(text)
    Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        OutlinedTextField(
            text, { text = it }, Modifier.weight(1f).heightIn(min = 56.dp), maxLines = 4, shape = RoundedCornerShape(28.dp),
            placeholder = { Text(stringResource(R.string.inbox_answer_hint)) },
            keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences, imeAction = ImeAction.Send),
            keyboardActions = KeyboardActions(onSend = { if (ok) onAnswer(item, null, text) }),
        )
        IconButton(onClick = { onAnswer(item, null, text) }, Modifier.size(48.dp), enabled = ok) {
            Icon(Icons.AutoMirrored.Filled.Send, stringResource(R.string.ui_send), tint = if (ok) Jarvis.Accent else Jarvis.TextMuted)
        }
    }
}

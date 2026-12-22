package io.github.jarvis.companion.ui.front

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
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
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.ui.AppViewModel
import io.github.jarvis.companion.ui.InboxCard
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.MarkdownText
import io.github.jarvis.companion.ui.MessageRow

/** Size of the orb at the side and the room it takes at the bottom of a page. */
val SIDE_ORB = 92.dp
val SIDE_ORB_SPACE = 100.dp

/** The raised box his words and cards stand in, over whatever section is open. */
@Composable
private fun Bubble(modifier: Modifier, content: @Composable () -> Unit) {
    val shape = RoundedCornerShape(18.dp)
    Column(
        modifier.clip(shape).background(Front.Bubble, shape).border(2.dp, Jarvis.Accent, shape).padding(horizontal = 14.dp, vertical = 11.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) { content() }
}

/** The small orb in the lower corner of a section ([shown]: it fades in with the panel), with the number of open questions on it. */
@Composable
fun BoxScope.SideOrb(vm: AppViewModel, talk: JarvisTalk, shown: () -> Float) {
    Box(Modifier.graphicsLayer { alpha = shown() }.align(Alignment.BottomEnd).padding(end = 12.dp, bottom = 8.dp)) {
        TalkOrb(vm, talk, SIDE_ORB)
        val n = talk.questions.size
        if (n > 0 && !talk.listening) {
            val open = stringResource(R.string.front_orb_card)
            val label = questionText(n)
            Box(
                Modifier.align(Alignment.TopEnd).offset(x = 8.dp, y = (-10).dp).size(48.dp).clip(CircleShape)
                    .clickable(role = Role.Button, onClickLabel = open) { talk.showCard() }.semantics { contentDescription = label },
                contentAlignment = Alignment.Center,
            ) {
                Box(Modifier.heightIn(min = 26.dp).clip(Jarvis.Pill).background(Jarvis.Warn).padding(horizontal = 9.dp, vertical = 2.dp), contentAlignment = Alignment.Center) {
                    Text(if (n > 9) "9+" else "$n", style = frontText(15f, FontWeight.SemiBold), color = if (io.github.jarvis.companion.ui.Appearance.dark) Front.Page else Front.High, maxLines = 1)
                }
            }
        }
    }
}

/** Listening, waiting or his answer, over the section and beside the orb. The front page shows the same in his line instead. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun BoxScope.AnswerBubble(vm: AppViewModel, talk: JarvisTalk, exchange: Exchange?, onConversation: () -> Unit) {
    val maxHeight = (LocalConfiguration.current.screenHeightDp * .45f).dp
    if (talk.listening) {
        Bubble(Modifier.align(Alignment.BottomStart).padding(start = 12.dp, end = 98.dp, bottom = 16.dp)) {
            Text(orbStatus(talk), style = frontText(16f), color = Front.Text)
            Text(stringResource(R.string.front_orb_send_hint), style = frontText(14f), color = Front.Muted)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                FrontPill(stringResource(R.string.front_talk_cancel), compact = true) { talk.cancel() }
                FrontPill(stringResource(R.string.front_talk_write), compact = true) { talk.write() }
            }
        }
        return
    }
    if (talk.panel != TalkPanel.ANSWER || exchange == null) return
    val answer = exchange.answer
    // a short answer fits beside the orb; a long one or a card takes the width above it
    val wide = answer != null && (answer.card != null || answer.files.isNotEmpty() || answer.text.length > 180)
    Bubble(
        if (wide) Modifier.align(Alignment.BottomCenter).padding(start = 12.dp, end = 12.dp, bottom = 104.dp).fillMaxWidth()
        else Modifier.align(Alignment.BottomStart).padding(start = 12.dp, end = 98.dp, bottom = 16.dp),
    ) {
        Row(verticalAlignment = Alignment.Top) {
            Column(Modifier.weight(1f, fill = wide).heightIn(max = maxHeight).verticalScroll(rememberScrollState()).semantics { liveRegion = LiveRegionMode.Polite }) {
                exchange.question?.let {
                    Text(stringResource(R.string.front_talk_you, it), style = frontText(13f), color = Front.Muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                if (answer != null) Answer(answer, vm)
                else Text(exchangeText(exchange.state), style = frontText(16f), color = if (exchange.state == ExchangeState.FAILED) Jarvis.Error else Front.Text)
            }
            IconButton(onClick = { talk.close() }) { Icon(Icons.Default.Close, stringResource(R.string.front_close), tint = Front.Muted) }
        }
        if (answer != null || exchange.state == ExchangeState.FAILED) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            FrontPill(stringResource(R.string.front_talk_write)) { talk.write() }
            FrontPill(stringResource(R.string.front_talk_conversation), onClick = onConversation)
        }
    }
}

@Composable
internal fun exchangeText(s: ExchangeState): String = stringResource(
    when (s) {
        ExchangeState.OFFLINE -> R.string.front_orb_offline_asked
        ExchangeState.FAILED -> R.string.front_orb_failed
        else -> R.string.front_orb_moment
    },
)

@Composable
private fun Answer(m: Message, vm: AppViewModel) {
    // cards, files and buttons look and work like in the conversation
    if (m.card != null || m.files.isNotEmpty() || m.actions.isNotEmpty()) MessageRow(m, vm)
    else MarkdownText(m.text)
}

/** The open question with its buttons; answering shows the next one until none is left. */
@Composable
fun BoxScope.QuestionCard(vm: AppViewModel, talk: JarvisTalk, bottom: Dp, busy: Set<String>, onOpen: (String) -> Unit, onAll: () -> Unit) {
    val item = talk.questions.firstOrNull() ?: return
    val maxHeight = (LocalConfiguration.current.screenHeightDp * .6f).dp
    Bubble(Modifier.align(Alignment.BottomCenter).padding(start = 12.dp, end = 12.dp, bottom = bottom).fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(questionText(talk.questions.size), Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite }, style = frontText(16f, FontWeight.SemiBold), color = Jarvis.Warn)
            IconButton(onClick = { talk.close() }) { Icon(Icons.Default.Close, stringResource(R.string.front_close), tint = Front.Muted) }
        }
        Column(Modifier.heightIn(max = maxHeight).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            InboxCard(item, vm.inbox, onOpen, focused = false, busy = item.id in busy) { vm.inbox.focus(item.id); onAll() }
        }
        if (talk.questions.size > 1) FrontPill(stringResource(R.string.front_talk_all), onClick = onAll)
    }
}

/** Typing to him from anywhere: one field above the keyboard. */
@Composable
fun BoxScope.TypeBox(talk: JarvisTalk) {
    val focus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    var value by remember { mutableStateOf(TextFieldValue(talk.draft, TextRange(talk.draft.length))) }
    LaunchedEffect(Unit) { focus.requestFocus(); keyboard?.show() }
    val send = {
        if (value.text.isNotBlank()) {
            keyboard?.hide()
            talk.send(value.text)
        }
    }
    Bubble(Modifier.align(Alignment.BottomCenter).padding(10.dp).fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value, { value = it; talk.draft = it.text }, Modifier.weight(1f).focusRequester(focus), maxLines = 5, shape = RoundedCornerShape(16.dp),
                placeholder = { Text(stringResource(R.string.front_talk_hint), color = Front.Muted) },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send), keyboardActions = KeyboardActions(onSend = { send() }),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedContainerColor = Front.Low, unfocusedContainerColor = Front.Low, focusedBorderColor = Jarvis.Accent,
                    unfocusedBorderColor = Front.Edge, cursorColor = Jarvis.Accent, focusedTextColor = Front.Text, unfocusedTextColor = Front.Text,
                ),
            )
            IconButton(onClick = send, enabled = value.text.isNotBlank()) {
                Icon(Icons.AutoMirrored.Filled.Send, stringResource(R.string.ui_send), tint = if (value.text.isBlank()) Front.Muted else Jarvis.Accent)
            }
            IconButton(onClick = { keyboard?.hide(); talk.close() }) { Icon(Icons.Default.Close, stringResource(R.string.front_close), tint = Front.Muted) }
        }
    }
}

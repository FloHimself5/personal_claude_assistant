package io.github.jarvis.companion.widget

import androidx.compose.runtime.rememberUpdatedState
import io.github.jarvis.companion.ui.kit.rememberDiscardAsk
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.OrbCanvas
import io.github.jarvis.companion.ui.OrbState
import io.github.jarvis.companion.ui.appStrings
import io.github.jarvis.companion.ui.markdownToAnnotated
import io.github.jarvis.companion.voice.SpeechPlayer
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.TextField

private val TOUCH = 48.dp
private const val MAX_TEXT = 4_000

/** The overlay's sheet: status, the turns of this visit, open approvals, the orb and the text field. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun TalkSheet(
    vm: TalkModel,
    onOrb: (OrbTap) -> Unit,
    onSay: (String) -> Unit,
    onChoose: (String) -> Unit,
    onStop: () -> Unit,
    onFix: (TalkFix) -> Unit,
    onOpenApp: () -> Unit,
    onClose: () -> Unit,
) {
    val ctx = LocalContext.current
    val st by vm.state.collectAsState()
    val turns by vm.turns.collectAsState()
    val playing by SpeechPlayer.playing.collectAsState()
    val level by AskStore.level.collectAsState()
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(st) {
        now = System.currentTimeMillis()
        while (st.busy) { // the elapsed seconds in the headline
            delay(500)
            now = System.currentTimeMillis()
        }
    }
    val strings = remember(ctx) { ctx.appStrings() }
    val v = TalkLogic.view(st, playing != null, AskService.resendable, now, strings)
    val activity = LocalActivity.current
    SideEffect { activity?.keepAwake(v.keepAwake) }

    var draft by rememberSaveable { mutableStateOf("") }
    val leave = rememberDiscardAsk(draft.isNotBlank(), onClose)
    if (draft.isNotBlank()) BackHandler(onBack = leave)
    val field = remember { FocusRequester() }
    val focus = LocalFocusManager.current
    val keyboard = LocalSoftwareKeyboardController.current
    val window = LocalWindowInfo.current
    LaunchedEffect(vm.focusField) {
        if (vm.focusField == 0) return@LaunchedEffect
        snapshotFlow { window.isWindowFocused }.first { it } // before that the keyboard request is ignored
        field.requestFocus()
        keyboard?.show()
        vm.focusField = 0 // not again after a rotation
    }
    val sendable = draft.isNotBlank() && !st.busy
    fun send() {
        if (!sendable) return
        onSay(draft)
        draft = ""
        focus.clearFocus()
    }

    val conf = LocalConfiguration.current
    // little room (keyboard up, landscape, very large text): the orb moves next to the text field
    val compact = WindowInsets.isImeVisible || conf.screenHeightDp < 520 || conf.fontScale > 1.6f
    val shape = RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp)

    val leaveNow by rememberUpdatedState(leave)
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.BottomCenter) {
        // a tap on the home screen behind the sheet closes it (TalkBack uses the close button)
        Box(Modifier.fillMaxSize().background(Color(0x80000000)).pointerInput(Unit) { detectTapGestures { leaveNow() } })
        Column(
            Modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top))
                .widthIn(max = 640.dp).fillMaxWidth().clip(shape).background(Jarvis.Panel, shape)
                .pointerInput(Unit) { detectTapGestures { } } // taps on the sheet do not reach the scrim
                .windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal + WindowInsetsSides.Bottom))
                .padding(start = 16.dp, end = 8.dp, top = 8.dp, bottom = 12.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    v.headline,
                    // not announced while listening or speaking: TalkBack would talk into the microphone or over the answer
                    Modifier.weight(1f).semantics { if (!v.keepAwake || v.orb == OrbState.NEEDS_YOU) liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.titleMedium,
                    color = if (v.orb == OrbState.NEEDS_YOU) Jarvis.Warn else Jarvis.Text,
                )
                TalkButton(stringResource(R.string.talk_open_app), onClick = onOpenApp)
                IconButton(onClick = leave, Modifier.size(TOUCH)) {
                    Icon(LineIcons.Close, stringResource(R.string.talk_close), tint = Jarvis.TextMuted)
                }
            }

            val scroll = rememberScrollState()
            // a new question scrolls into view; a growing answer stays where the reader is
            LaunchedEffect(turns.size, v.transcript) { if (turns.isNotEmpty()) scroll.animateScrollTo(scroll.maxValue) }
            Column(
                Modifier.weight(1f, fill = false).fillMaxWidth().padding(end = 8.dp).verticalScroll(scroll),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                turns.forEach { t ->
                    if (t.question.isNotBlank()) You(t.question)
                    Answer(t.answer, muted = true)
                }
                if (v.transcript.isNotBlank()) You(v.transcript)
                if (v.answer.isNotBlank()) Answer(v.answer, Modifier.semantics { if (!v.keepAwake) liveRegion = LiveRegionMode.Polite })
                if (vm.actionNote.isNotEmpty()) Text(vm.actionNote, color = Jarvis.Ok, style = MaterialTheme.typography.bodyMedium)
                if (v.error.isNotEmpty()) {
                    Text(v.error, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = Jarvis.Warn, style = MaterialTheme.typography.bodyLarge)
                }
            }
            // outside the scrolling text, so an approval is never hidden below a long answer
            if (v.choices.isNotEmpty() || v.fixes.isNotEmpty()) {
                FlowRow(
                    Modifier.fillMaxWidth().padding(top = 8.dp, end = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    v.choices.forEach { b -> TalkButton(b.label) { onChoose(b.actionId) } }
                    v.fixes.forEachIndexed { i, f -> TalkButton(stringResource(f.label), strong = i == 0) { onFix(f) } }
                }
            }

            if (!compact) {
                TalkOrb(v, level, 148.dp, onOrb)
                Text(stringResource(hint(v.tap)), Modifier.clearAndSetSemantics { }, style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)
            }
            if (v.canStop) TalkButton(stringResource(R.string.talk_stop), Modifier.padding(top = 8.dp), strong = true, onClick = onStop)

            Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                if (compact) TalkOrb(v, level, 56.dp, onOrb, Modifier.padding(end = 8.dp))
                TextField(
                    value = draft,
                    onValueChange = { draft = it.take(MAX_TEXT) },
                    modifier = Modifier.weight(1f).heightIn(min = 56.dp).focusRequester(field),
                    placeholder = { Text(stringResource(R.string.talk_type_hint)) },
                    maxLines = 4,
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences, imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { send() }),
                )
                IconButton(onClick = { send() }, Modifier.size(TOUCH), enabled = sendable) {
                    Icon(LineIcons.Send, stringResource(R.string.ui_send), tint = if (sendable) Jarvis.Accent else Jarvis.TextMuted)
                }
            }
        }
    }
}

private fun hint(tap: OrbTap): Int = when (tap) {
    OrbTap.LISTEN -> R.string.talk_hint_tap
    OrbTap.SEND -> R.string.talk_hint_send
    OrbTap.INTERRUPT -> R.string.talk_hint_interrupt
    OrbTap.NONE -> R.string.talk_hint_busy
}

/** The app's orb as one big button; TalkBack reads what a tap does, and the state. */
@Composable
private fun TalkOrb(v: TalkView, level: Float, size: Dp, onOrb: (OrbTap) -> Unit, modifier: Modifier = Modifier) {
    val label = stringResource(v.tap.label)
    OrbCanvas(
        v.orb, level, diameter = size,
        modifier = modifier.clip(CircleShape).clickable(enabled = v.tap != OrbTap.NONE) { onOrb(v.tap) }.clearAndSetSemantics {
            role = Role.Button
            contentDescription = label
            stateDescription = v.headline
            if (v.tap == OrbTap.NONE) disabled() else onClick { onOrb(v.tap); true }
        },
    )
}

@Composable
private fun You(text: String) =
    Text(stringResource(R.string.w_you, text), style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)

@Composable
private fun Answer(text: String, modifier: Modifier = Modifier, muted: Boolean = false) {
    val colors = MaterialTheme.colorScheme
    val annotated = remember(text, colors) { markdownToAnnotated(text, colors.primary, colors.surfaceContainerHighest) }
    Text(annotated, modifier, style = MaterialTheme.typography.bodyLarge, color = if (muted) Jarvis.TextMuted else Jarvis.Text)
}

/** Like the app's pill, but at least 48 dp high and with a label that may wrap (approval texts, large fonts). */
@Composable
internal fun TalkButton(text: String, modifier: Modifier = Modifier, strong: Boolean = false, onClick: () -> Unit) {
    val shape = Jarvis.Control
    Box(
        modifier.heightIn(min = TOUCH).widthIn(min = TOUCH).clip(shape)
            .background(if (strong) Jarvis.AccentDim else Jarvis.Surface, shape)
            .clickable(role = Role.Button, onClick = onClick).padding(horizontal = 16.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, style = MaterialTheme.typography.labelLarge, color = Jarvis.Text) }
}

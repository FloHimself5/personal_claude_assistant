package io.github.jarvis.companion.ui.kit

import kotlinx.coroutines.launch
import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import androidx.compose.runtime.setValue
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.mutableStateOf
import androidx.compose.material3.TextButton
import androidx.compose.material3.Text
import androidx.compose.material3.SheetValue
import androidx.compose.material3.ModalBottomSheetProperties
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButtonDefaults
import androidx.compose.material3.SheetState
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.TextFieldColors
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.compose.ui.window.SecureFlagPolicy
import androidx.core.graphics.drawable.toDrawable
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.LocalStep
import io.github.jarvis.companion.ui.glass
import androidx.compose.material3.AlertDialog as M3AlertDialog
import androidx.compose.material3.Button as M3Button
import androidx.compose.material3.Checkbox as M3Checkbox
import androidx.compose.material3.DropdownMenu as M3DropdownMenu
import androidx.compose.material3.FilterChip as M3FilterChip
import androidx.compose.material3.FloatingActionButton as M3FloatingActionButton
import androidx.compose.material3.ModalBottomSheet as M3ModalBottomSheet
import androidx.compose.material3.RadioButton as M3RadioButton
import androidx.compose.material3.Slider as M3Slider
import androidx.compose.material3.Snackbar as M3Snackbar
import androidx.compose.material3.SnackbarHost as M3SnackbarHost
import androidx.compose.material3.Switch as M3Switch

/*
 * The app's controls: Material's behaviour (touch, focus, TalkBack) with the kiosk's look. Screens import these instead of the
 * androidx.compose.material3 ones (LookTest checks it), so the look lives in one place: no outlines, fills one step
 * above what they lie on (LocalStep), blue = the action, amber = on, the text colour = the current choice.
 */

/** The fill of a control: one step above its surroundings, at least a control's own step. */
@Composable
private fun controlFill(): Color = Jarvis.step(LocalStep.current.coerceAtLeast(1))

/** The one action of a screen or dialog: filled blue. */
@Composable
fun Button(
    onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true, danger: Boolean = false,
    contentPadding: PaddingValues = PaddingValues(horizontal = 20.dp, vertical = 10.dp), content: @Composable RowScope.() -> Unit,
) = M3Button(
    onClick, modifier.heightIn(min = 48.dp), enabled, Jarvis.Control,
    ButtonDefaults.buttonColors(
        containerColor = if (danger) Jarvis.Error else Jarvis.Accent, contentColor = if (danger) MaterialTheme.colorScheme.onError else Jarvis.OnAccent,
        disabledContainerColor = controlFill(), disabledContentColor = Jarvis.TextMuted,
    ),
    contentPadding = contentPadding, content = content,
)

/** Every other action: a quiet neutral fill. */
@Composable
fun TonalButton(
    onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true,
    contentPadding: PaddingValues = PaddingValues(horizontal = 20.dp, vertical = 10.dp), content: @Composable RowScope.() -> Unit,
) = M3Button(
    onClick, modifier.heightIn(min = 48.dp), enabled, Jarvis.Control,
    ButtonDefaults.buttonColors(
        containerColor = controlFill(), contentColor = Jarvis.Text, disabledContainerColor = controlFill().copy(alpha = .5f), disabledContentColor = Jarvis.TextMuted,
    ),
    contentPadding = contentPadding, content = content,
)

/** A plain card for content that brings its own padding; the usual card is `GlassCard`. */
@Composable
fun Card(modifier: Modifier = Modifier, tint: Color = Color.Transparent, content: @Composable ColumnScope.() -> Unit) =
    Column(modifier.glass(fill = tint.compositeOver(Jarvis.step(LocalStep.current)))) { CompositionLocalProvider(LocalStep provides LocalStep.current + 1) { content() } }

@Composable
fun FloatingActionButton(onClick: () -> Unit, modifier: Modifier = Modifier, containerColor: Color = Jarvis.Accent, content: @Composable () -> Unit) =
    M3FloatingActionButton(onClick, modifier, Jarvis.Card, containerColor, if (containerColor == Jarvis.Accent) Jarvis.OnAccent else Jarvis.Text, content = content)

/** A choice among several; the current one is filled with the text colour. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FilterChip(
    selected: Boolean, onClick: () -> Unit, label: @Composable () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true,
    leadingIcon: (@Composable () -> Unit)? = null, trailingIcon: (@Composable () -> Unit)? = null,
) = M3FilterChip(
    selected, onClick, label, modifier.heightIn(min = 40.dp), enabled, leadingIcon, trailingIcon, Jarvis.Chip,
    FilterChipDefaults.filterChipColors(
        containerColor = controlFill(), labelColor = Jarvis.Text, iconColor = Jarvis.TextMuted,
        disabledContainerColor = controlFill().copy(alpha = .5f), disabledLabelColor = Jarvis.TextMuted,
        selectedContainerColor = Jarvis.Text, selectedLabelColor = Jarvis.BgBottom, selectedLeadingIconColor = Jarvis.BgBottom, selectedTrailingIconColor = Jarvis.BgBottom,
    ),
    border = null,
)

/** On is amber, like a lit room on the kiosk. */
@Composable
fun Switch(checked: Boolean, onCheckedChange: ((Boolean) -> Unit)?, modifier: Modifier = Modifier, enabled: Boolean = true) = M3Switch(
    checked, onCheckedChange, modifier, enabled = enabled,
    colors = SwitchDefaults.colors(
        checkedTrackColor = Jarvis.On, checkedThumbColor = Jarvis.OnOn, checkedBorderColor = Color.Transparent,
        uncheckedTrackColor = Jarvis.SurfaceStrong, uncheckedThumbColor = Jarvis.TextMuted, uncheckedBorderColor = Color.Transparent,
        disabledCheckedTrackColor = Jarvis.On.copy(alpha = .4f), disabledCheckedThumbColor = Jarvis.OnOn, disabledCheckedBorderColor = Color.Transparent,
        disabledUncheckedTrackColor = Jarvis.SurfaceStrong.copy(alpha = .5f), disabledUncheckedThumbColor = Jarvis.TextMuted.copy(alpha = .5f), disabledUncheckedBorderColor = Color.Transparent,
    ),
)

@Composable
fun Checkbox(checked: Boolean, onCheckedChange: ((Boolean) -> Unit)?, modifier: Modifier = Modifier, enabled: Boolean = true) = M3Checkbox(
    checked, onCheckedChange, modifier, enabled,
    CheckboxDefaults.colors(checkedColor = Jarvis.Text, checkmarkColor = Jarvis.BgBottom, uncheckedColor = Jarvis.TextMuted),
)

@Composable
fun RadioButton(selected: Boolean, onClick: (() -> Unit)?, modifier: Modifier = Modifier, enabled: Boolean = true) =
    M3RadioButton(selected, onClick, modifier, enabled, RadioButtonDefaults.colors(selectedColor = Jarvis.Text, unselectedColor = Jarvis.TextMuted))

/** A level (brightness): dark track, amber up to the level. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun Slider(
    value: Float, onValueChange: (Float) -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true,
    valueRange: ClosedFloatingPointRange<Float> = 0f..1f, onValueChangeFinished: (() -> Unit)? = null,
) {
    val source = remember { MutableInteractionSource() }
    val colors = SliderDefaults.colors(activeTrackColor = Jarvis.On, inactiveTrackColor = Jarvis.SurfaceStrong, thumbColor = Jarvis.Text)
    M3Slider(
        value, onValueChange, modifier, enabled, onValueChangeFinished, colors, source, valueRange = valueRange,
        thumb = { Box(Modifier.size(width = 8.dp, height = 28.dp).background(Jarvis.Text, Jarvis.Pill)) },
        track = { SliderDefaults.Track(it, Modifier.height(12.dp), colors = colors, drawStopIndicator = null, thumbTrackGapSize = 4.dp, trackInsideCornerSize = 3.dp) },
    )
}

// ---- things that open over the page ----------------------------------------------------------------

@Composable
fun AlertDialog(
    onDismissRequest: () -> Unit, confirmButton: @Composable () -> Unit, modifier: Modifier = Modifier,
    dismissButton: (@Composable () -> Unit)? = null, icon: (@Composable () -> Unit)? = null,
    title: (@Composable () -> Unit)? = null, text: (@Composable () -> Unit)? = null, properties: DialogProperties = DialogProperties(),
) = CompositionLocalProvider(LocalStep provides 1) {
    M3AlertDialog(
        onDismissRequest, confirmButton, modifier, dismissButton, icon,
        title?.let { t -> { androidx.compose.material3.ProvideTextStyle(MaterialTheme.typography.titleLarge) { t() } } }, text,
        shape = Jarvis.PanelShape, containerColor = Jarvis.Panel, iconContentColor = Jarvis.Text, titleContentColor = Jarvis.Text, textContentColor = Jarvis.Text,
        tonalElevation = 0.dp, properties = properties,
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ModalBottomSheet(
    onDismissRequest: () -> Unit, modifier: Modifier = Modifier, sheetState: SheetState = rememberModalBottomSheetState(), content: @Composable ColumnScope.() -> Unit,
) = BackSheet(onDismissRequest, modifier, sheetState, null, content)

/** Back closes a sheet with one press; Material would first shrink a tall one to half its height. [onBack] = something else than closing. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun BackSheet(onDismissRequest: () -> Unit, modifier: Modifier, sheetState: SheetState, onBack: (() -> Unit)?, content: @Composable ColumnScope.() -> Unit) =
    CompositionLocalProvider(LocalStep provides 1) {
        val scope = rememberCoroutineScope()
        M3ModalBottomSheet(
            onDismissRequest, modifier, sheetState, containerColor = Jarvis.Panel, contentColor = Jarvis.Text, tonalElevation = 0.dp,
            properties = ModalBottomSheetProperties(shouldDismissOnBackPress = false),
        ) {
            BackHandler { onBack?.invoke() ?: scope.launch { sheetState.hide() }.invokeOnCompletion { if (!sheetState.isVisible) onDismissRequest() } }
            content()
        }
    }

/**
 * A sheet with a form in it: Back, a swipe down and a tap beside it ask before anything typed is lost. [fields] is what the
 * form holds now; it counts as changed when it differs from what the form was opened with.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FormSheet(fields: List<Any?>, onClose: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    val changed = rememberChanged(fields)
    val leave = rememberDiscardAsk(changed, onClose)
    FormSheet(changed, leave, onClose, content = content)
}

/** [leave] is asked instead of closing while [hold] is true; [back] = what the Back key does (closing when null). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FormSheet(hold: Boolean, leave: () -> Unit, onClose: () -> Unit, back: (() -> Unit)? = leave.takeIf { hold }, content: @Composable ColumnScope.() -> Unit) {
    val held by rememberUpdatedState(hold)
    val leaveNow by rememberUpdatedState(leave)
    val sheet = rememberModalBottomSheetState(
        skipPartiallyExpanded = true,
        confirmValueChange = { to -> if (to == SheetValue.Hidden && held) { leaveNow(); false } else true },
    )
    BackSheet(onClose, Modifier, sheet, back, content)
}

/** Whether [fields] differ from what they were when the form was opened. */
@Composable
fun rememberChanged(fields: List<Any?>): Boolean {
    val now = fields.toString()
    val first = rememberSaveable { now }
    return now != first
}

/** The way out of a form: closes it, or asks first when something was typed ([changed]). */
@Composable
fun rememberDiscardAsk(changed: Boolean, close: () -> Unit): () -> Unit {
    var ask by remember { mutableStateOf(false) }
    if (ask) AlertDialog(
        onDismissRequest = { ask = false },
        title = { Text(stringResource(R.string.form_discard_title)) },
        confirmButton = { TextButton(onClick = { ask = false; close() }) { Text(stringResource(R.string.post_discard)) } },
        dismissButton = { TextButton(onClick = { ask = false }) { Text(stringResource(R.string.post_keep_editing)) } },
    )
    return { if (changed) ask = true else close() }
}

/** A page over the page (map, running workout, driving): the bars behind the clock and the gesture line have its colour too. */
@Composable
fun FullScreenDialog(onDismissRequest: () -> Unit, securePolicy: SecureFlagPolicy = SecureFlagPolicy.Inherit, color: Color = Jarvis.BgBottom, content: @Composable () -> Unit) =
    Dialog(onDismissRequest, DialogProperties(usePlatformDefaultWidth = false, securePolicy = securePolicy)) {
        val window = (LocalView.current.parent as? DialogWindowProvider)?.window
        SideEffect {
            window?.setBackgroundDrawable(color.toArgb().toDrawable())
            window?.setDimAmount(0f)
        }
        CompositionLocalProvider(LocalStep provides 0) { content() }
    }

/** Menus lie on cards and sheets alike, so they take the step above both. */
@Composable
fun DropdownMenu(expanded: Boolean, onDismissRequest: () -> Unit, modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) =
    M3DropdownMenu(expanded, onDismissRequest, modifier, shape = Jarvis.Control, containerColor = Jarvis.Surface, tonalElevation = 0.dp, content = content)

@Composable
fun SnackbarHost(hostState: SnackbarHostState, modifier: Modifier = Modifier) = M3SnackbarHost(hostState, modifier) {
    M3Snackbar(it, shape = Jarvis.Control, containerColor = Jarvis.SurfaceStrong, contentColor = Jarvis.Text, actionColor = Jarvis.Accent, dismissActionContentColor = Jarvis.TextMuted)
}

// ---- text fields -----------------------------------------------------------------------------------

@Composable
private fun fieldColors(): TextFieldColors = TextFieldDefaults.colors(
    focusedTextColor = Jarvis.Text, unfocusedTextColor = Jarvis.Text, cursorColor = Jarvis.Accent,
    focusedLabelColor = Jarvis.TextMuted, unfocusedLabelColor = Jarvis.TextMuted, focusedPlaceholderColor = Jarvis.TextMuted, unfocusedPlaceholderColor = Jarvis.TextMuted,
    focusedLeadingIconColor = Jarvis.TextMuted, unfocusedLeadingIconColor = Jarvis.TextMuted, focusedTrailingIconColor = Jarvis.TextMuted, unfocusedTrailingIconColor = Jarvis.TextMuted,
    focusedSupportingTextColor = Jarvis.TextMuted, unfocusedSupportingTextColor = Jarvis.TextMuted, errorTextColor = Jarvis.Text, disabledTextColor = Jarvis.TextMuted,
)

/** Fields with a label usually stand below each other in a plain column: they keep the distance themselves. */
private fun gap(label: Boolean): Modifier = if (label) Modifier.padding(vertical = 4.dp) else Modifier

/** The filled box of a field: no outline, only the blue focus ring (red when the value is wrong). */
@Composable
private fun FieldBox(source: MutableInteractionSource, isError: Boolean, shape: Shape) {
    val focused by source.collectIsFocusedAsState()
    val ring = if (isError) Jarvis.Error else if (focused) Jarvis.Accent else null
    Box(Modifier.background(controlFill(), shape).then(if (ring != null) Modifier.border(2.dp, ring, shape) else Modifier))
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TextField(
    value: String, onValueChange: (String) -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true, readOnly: Boolean = false,
    textStyle: TextStyle = LocalTextStyle.current, label: (@Composable () -> Unit)? = null, placeholder: (@Composable () -> Unit)? = null,
    leadingIcon: (@Composable () -> Unit)? = null, trailingIcon: (@Composable () -> Unit)? = null, prefix: (@Composable () -> Unit)? = null, suffix: (@Composable () -> Unit)? = null,
    supportingText: (@Composable () -> Unit)? = null, isError: Boolean = false, visualTransformation: VisualTransformation = VisualTransformation.None,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default, keyboardActions: KeyboardActions = KeyboardActions.Default,
    singleLine: Boolean = false, maxLines: Int = if (singleLine) 1 else Int.MAX_VALUE, minLines: Int = 1, shape: Shape = Jarvis.Control,
) {
    val source = remember { MutableInteractionSource() }
    BasicTextField(
        value, onValueChange, modifier.then(gap(label != null)).defaultMinSize(minWidth = 64.dp, minHeight = 56.dp), enabled, readOnly,
        textStyle.merge(TextStyle(color = if (enabled) Jarvis.Text else Jarvis.TextMuted)), keyboardOptions, keyboardActions, singleLine, maxLines, minLines, visualTransformation,
        interactionSource = source, cursorBrush = SolidColor(Jarvis.Accent),
    ) { inner ->
        TextFieldDefaults.DecorationBox(
            value, inner, enabled, singleLine, visualTransformation, source, isError, label, placeholder, leadingIcon, trailingIcon, prefix, suffix, supportingText,
            colors = fieldColors(), container = { FieldBox(source, isError, shape) },
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TextField(
    value: TextFieldValue, onValueChange: (TextFieldValue) -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true,
    textStyle: TextStyle = LocalTextStyle.current, label: (@Composable () -> Unit)? = null, placeholder: (@Composable () -> Unit)? = null,
    leadingIcon: (@Composable () -> Unit)? = null, trailingIcon: (@Composable () -> Unit)? = null, isError: Boolean = false,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default, keyboardActions: KeyboardActions = KeyboardActions.Default,
    singleLine: Boolean = false, maxLines: Int = if (singleLine) 1 else Int.MAX_VALUE, minLines: Int = 1, shape: Shape = Jarvis.Control,
) {
    val source = remember { MutableInteractionSource() }
    BasicTextField(
        value, onValueChange, modifier.then(gap(label != null)).defaultMinSize(minWidth = 64.dp, minHeight = 56.dp), enabled, false,
        textStyle.merge(TextStyle(color = if (enabled) Jarvis.Text else Jarvis.TextMuted)), keyboardOptions, keyboardActions, singleLine, maxLines, minLines, VisualTransformation.None,
        interactionSource = source, cursorBrush = SolidColor(Jarvis.Accent),
    ) { inner ->
        TextFieldDefaults.DecorationBox(
            value.text, inner, enabled, singleLine, VisualTransformation.None, source, isError, label, placeholder, leadingIcon, trailingIcon,
            colors = fieldColors(), container = { FieldBox(source, isError, shape) },
        )
    }
}

package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/*
 * Training building blocks (design system additions, docs/design-system/MAPPING.md): SegmentedControl, Stepper, SetRow, RuleChip.
 * Tokens map to the existing theme: track = Jarvis.Surface (bg2), selected = Accent 22 % (accent-dim), done = Ok 12 %,
 * current = Accent border, muted = TextMuted, radius Pill (99) / Card (16), touch 48-56 dp, numbers in tnum.
 */

/** Pill-shaped switch between 2-4 views or options, 48 dp touch height. */
@Composable
fun SegmentedControl(labels: List<String>, selected: Int, modifier: Modifier = Modifier, onPick: (Int) -> Unit) {
    Row(modifier.fillMaxWidth().clip(Jarvis.Pill).background(Jarvis.Surface, Jarvis.Pill).border(1.dp, Jarvis.BorderSoft, Jarvis.Pill).padding(3.dp)) {
        labels.forEachIndexed { i, l ->
            Box(
                Modifier.weight(1f).heightIn(min = 48.dp).clip(Jarvis.Pill)
                    .background(if (i == selected) Jarvis.Accent.copy(alpha = 0.22f) else Color.Transparent, Jarvis.Pill)
                    .clickable { onPick(i) },
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    l, color = if (i == selected) Jarvis.Text else Jarvis.TextMuted, maxLines = 1,
                    style = MaterialTheme.typography.labelLarge.copy(fontWeight = if (i == selected) FontWeight.SemiBold else FontWeight.Medium),
                )
            }
        }
    }
}

/** − value + with a unit caption; the value can also be typed ([onType] null = read only). Touch size [size] (44-56 dp). */
@Composable
fun Stepper(
    value: String,
    unit: String,
    onMinus: () -> Unit,
    onPlus: () -> Unit,
    modifier: Modifier = Modifier,
    onType: ((String) -> Unit)? = null,
    size: Dp = 56.dp,
) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onMinus, Modifier.size(size)) { Text("−", style = MaterialTheme.typography.headlineMedium, color = Jarvis.Text) }
        Column(
            Modifier.weight(1f).clip(Jarvis.Card).border(1.dp, Jarvis.Border, Jarvis.Card).padding(horizontal = 4.dp, vertical = 6.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            val style = MaterialTheme.typography.headlineSmall.copy(fontFeatureSettings = "tnum", color = Jarvis.Text, textAlign = TextAlign.Center)
            if (onType != null) {
                BasicTextField(
                    value = value, onValueChange = onType, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), textStyle = style,
                    cursorBrush = SolidColor(Jarvis.Accent), modifier = Modifier.fillMaxWidth(),
                )
            } else Text(value.ifBlank { "–" }, style = style, modifier = Modifier.fillMaxWidth())
            if (unit.isNotBlank()) Text(unit, style = MaterialTheme.typography.labelSmall, color = Jarvis.TextMuted)
        }
        IconButton(onClick = onPlus, Modifier.size(size)) { Icon(Icons.Default.Add, null, Modifier.size(28.dp), tint = Jarvis.Text) }
    }
}

enum class SetRowState { PLAN, CURRENT, DONE, FUTURE }

/**
 * One set of an exercise: number (or W for a warm-up), previous value, kg and reps cells, and the check. The cells open [editor]
 * (steppers) below the row. States: done = ok tint + check, current = accent outline, future = muted.
 */
@Composable
fun SetRow(
    label: String,
    previous: String,
    kg: String,
    reps: String,
    state: SetRowState,
    modifier: Modifier = Modifier,
    kgUnit: String = "",
    showKg: Boolean = true,
    pr: Boolean = false,
    onCheck: () -> Unit = {},
    onEdit: (() -> Unit)? = null,
    onLabel: (() -> Unit)? = null,
    editor: (@Composable () -> Unit)? = null,
) {
    val done = state == SetRowState.DONE
    val fill = if (done) Jarvis.Ok.copy(alpha = 0.12f) else Jarvis.Surface
    val border = when (state) { SetRowState.CURRENT -> Jarvis.Accent; SetRowState.DONE -> Jarvis.Ok.copy(alpha = 0.35f); else -> Jarvis.BorderSoft }
    Column(modifier.fillMaxWidth().alpha(if (state == SetRowState.FUTURE) 0.7f else 1f).clip(Jarvis.Card).background(fill, Jarvis.Card).border(if (state == SetRowState.CURRENT) 2.dp else 1.dp, border, Jarvis.Card)) {
        Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(start = 10.dp, end = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.width(30.dp).then(if (onLabel != null) Modifier.clickable(onClick = onLabel) else Modifier), contentAlignment = Alignment.CenterStart) {
                Text(label, color = if (label == "W") Jarvis.TextMuted else Jarvis.Text, style = MaterialTheme.typography.titleSmall)
            }
            Text(previous.ifBlank { "–" }, Modifier.weight(1.2f), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall.copy(fontFeatureSettings = "tnum"), maxLines = 1)
            val cell = Modifier.weight(1f).heightIn(min = 48.dp).then(if (onEdit != null) Modifier.clickable(onClick = onEdit) else Modifier)
            if (showKg) {
                Box(cell, contentAlignment = Alignment.Center) { Cell(kg, kgUnit) }
            }
            Box(cell, contentAlignment = Alignment.Center) { Cell(reps, "") }
            FilledIconButton(
                onClick = onCheck, Modifier.size(48.dp),
                colors = IconButtonDefaults.filledIconButtonColors(
                    containerColor = if (done) Jarvis.Ok else Jarvis.Accent, contentColor = Jarvis.OnAccent,
                ),
            ) { Icon(Icons.Default.Check, null) }
        }
        if (pr) Text("◆", Modifier.padding(start = 12.dp, bottom = 4.dp), color = Color(0xFFF0A030), style = MaterialTheme.typography.labelMedium)
        editor?.invoke()
    }
}

@Composable
private fun Cell(value: String, unit: String) {
    Row(verticalAlignment = Alignment.Bottom) {
        Text(value.ifBlank { "–" }, style = MaterialTheme.typography.bodyLarge.copy(fontFeatureSettings = "tnum", fontWeight = FontWeight.SemiBold), color = Jarvis.Text)
        if (unit.isNotBlank() && value.isNotBlank()) Text(" $unit", style = MaterialTheme.typography.labelSmall, color = Jarvis.TextMuted)
    }
}

enum class RuleTone { OK, WARN, ACCENT, MUTED }

/** Small chip for a progression rule or proposal: "+2.5 kg" (ok), "8–12" (accent), "fixed" (muted), "−10 %" (warn). */
@Composable
fun RuleChip(text: String, tone: RuleTone, modifier: Modifier = Modifier) {
    val c = when (tone) { RuleTone.OK -> Jarvis.Ok; RuleTone.WARN -> Jarvis.Warn; RuleTone.ACCENT -> Jarvis.Accent; RuleTone.MUTED -> Jarvis.TextMuted }
    Text(
        text, modifier.clip(Jarvis.Pill).background(c.copy(alpha = 0.14f), Jarvis.Pill).padding(horizontal = 10.dp, vertical = 4.dp),
        color = c, style = MaterialTheme.typography.labelMedium, maxLines = 1,
    )
}

/** Tone of the chip of a rule kind. */
fun ruleTone(kind: String): RuleTone = when (kind) { "linear" -> RuleTone.OK; "double" -> RuleTone.ACCENT; else -> RuleTone.MUTED }

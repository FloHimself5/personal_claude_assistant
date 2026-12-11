package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.jarvis.companion.data.MoneyBucket
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.data.MoneyPerson
import java.time.YearMonth
import kotlin.math.roundToInt

/** Digits of equal width so amounts line up in columns. */
val Tnum = TextStyle(fontFeatureSettings = "tnum")

/** Seven categorical colours that stay apart on the dark background (6 ranks + a quiet slate for "other"). */
private val PALETTE = listOf(
    Color(0xFF56B4E9), Color(0xFFF0A030), Color(0xFF3DD6A0), Color(0xFFF2708A),
    Color(0xFFA98BFF), Color(0xFFE6DC52), Color(0xFF8696A3),
)

/** The two people in a split: me in the accent colour, the partner in violet. */
fun personColor(isMe: Boolean): Color = if (isMe) Jarvis.Accent else Color(0xFFA98BFF)

/** Small round avatar with the payer's initial. */
@Composable
fun PayerAvatar(name: String, isMe: Boolean, size: Int = 24) {
    val c = personColor(isMe)
    Box(Modifier.size(size.dp).clip(CircleShape).background(c.copy(alpha = 0.22f)), Alignment.Center) {
        Text(name.trim().take(1).uppercase(), color = c, style = MaterialTheme.typography.labelSmall.copy(fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold))
    }
}

/** Donut of the top 6 categories plus "other"; legend with share and amount underneath. */
@Composable
fun CategoryDonut(rows: List<MoneyBucket>, currency: String) {
    val pos = rows.filter { it.sumCents > 0 }
    if (pos.isEmpty()) { Text(stringResource(R.string.ui_no_spending_in_this_period), color = Jarvis.TextMuted); return }
    val top = pos.take(6)
    val otherSum = pos.drop(6).sumOf { it.sumCents }
    val slices = top.mapIndexed { i, b -> Triple(MoneyFormat.category(b.key), b.sumCents, PALETTE[i]) } +
        (if (otherSum > 0) listOf(Triple(stringResource(R.string.mny_other), otherSum, PALETTE.last())) else emptyList())
    val total = slices.sumOf { it.second }.coerceAtLeast(1)
    Column(verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
            Box(Modifier.size(168.dp), contentAlignment = Alignment.Center) {
                Canvas(Modifier.size(168.dp)) {
                    val stroke = 24.dp.toPx()
                    val d = size.minDimension - stroke
                    var start = -90f
                    slices.forEach { (_, v, c) ->
                        val sweep = 360f * v / total
                        drawArc(c, start, (sweep - 2f).coerceAtLeast(0.5f), false, Offset(stroke / 2, stroke / 2), Size(d, d), style = Stroke(stroke, cap = StrokeCap.Butt))
                        start += sweep
                    }
                }
                Text(MoneyFormat.cents(total, currency), style = Tnum.merge(MaterialTheme.typography.titleMedium), color = Jarvis.Text, textAlign = TextAlign.Center, modifier = Modifier.padding(36.dp))
            }
        }
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            slices.forEach { (n, v, c) ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(12.dp).clip(CircleShape).background(c))
                    Text(n, Modifier.weight(1f).padding(start = 10.dp), color = Jarvis.Text, maxLines = 1, style = MaterialTheme.typography.bodyMedium)
                    Text(stringResource(R.string.ui_percent, (100.0 * v / total).roundToInt()), Modifier.padding(end = 12.dp), color = Jarvis.TextMuted, style = Tnum.merge(MaterialTheme.typography.bodySmall))
                    Text(MoneyFormat.cents(v, currency), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.bodyMedium))
                }
            }
        }
    }
}

/**
 * Last 12 months as bars with the average as a dashed line; [highlight] (the month in view) stays bright and the
 * rest dims. Tapping a bar reports its `YYYY-MM`; tapping the picked bar again reports null.
 */
@Composable
fun MonthBars(rows: List<MoneyBucket>, selected: String?, highlight: String?, currency: String, onPick: (String?) -> Unit) {
    val now = YearMonth.now()
    val months = (11 downTo 0).map { now.minusMonths(it.toLong()).toString() }
    val byKey = rows.associate { it.key to it.sumCents }
    val values = months.map { (byKey[it] ?: 0L).coerceAtLeast(0) }
    val max = (values.maxOrNull() ?: 0L).coerceAtLeast(1)
    val active = values.filter { it > 0 }
    val avg = if (active.isEmpty()) 0L else active.sum() / active.size
    val pick = selected ?: highlight ?: months.last()
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text("${MoneyFormat.monthShort(pick)} ${pick.take(4)}", color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        Text(MoneyFormat.cents(byKey[pick] ?: 0, currency), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.headlineSmall))
        Canvas(
            Modifier.fillMaxWidth().height(132.dp).padding(top = 8.dp).pointerInput(months, selected) {
                detectTapGestures { p ->
                    val i = (p.x / (size.width / months.size)).toInt().coerceIn(0, months.lastIndex)
                    onPick(if (months[i] == selected) null else months[i])
                }
            },
        ) {
            val slot = size.width / months.size
            val bar = slot * 0.6f
            drawLine(Jarvis.BorderSoft, Offset(0f, size.height), Offset(size.width, size.height), 1.dp.toPx())
            values.forEachIndexed { i, v ->
                val h = (size.height - 4.dp.toPx()) * v / max
                val lit = highlight == null || months[i] == highlight
                val c = if (lit) Jarvis.Accent else Jarvis.Accent.copy(alpha = 0.3f)
                drawRoundRect(c, Offset(i * slot + (slot - bar) / 2, size.height - h), Size(bar, h.coerceAtLeast(if (v > 0) 2.dp.toPx() else 0f)), CornerRadius(4.dp.toPx()))
            }
            if (avg > 0) {
                val y = size.height - (size.height - 4.dp.toPx()) * avg / max
                drawLine(Jarvis.Warn, Offset(0f, y), Offset(size.width, y), 1.5.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 8f)))
            }
        }
        Row(Modifier.fillMaxWidth()) {
            months.forEach { m ->
                Text(
                    MoneyFormat.monthShort(m).take(1), Modifier.weight(1f), textAlign = TextAlign.Center,
                    color = if (m == highlight) Jarvis.Accent else Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall,
                )
            }
        }
        if (avg > 0) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 4.dp)) {
                Canvas(Modifier.size(width = 18.dp, height = 2.dp)) { drawLine(Jarvis.Warn, Offset(0f, 1f), Offset(size.width, 1f), 2.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(6f, 5f))) }
                Text(stringResource(R.string.ui_avg_month, MoneyFormat.cents(avg, currency)), color = Jarvis.TextMuted, style = Tnum.merge(MaterialTheme.typography.bodySmall))
            }
        }
    }
}

/** Who paid and who consumed, as two stacked bars sharing one scale and one legend. */
@Composable
fun PersonSplit(persons: List<MoneyPerson>, names: Map<String, String>, meKey: String, currency: String) {
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        StackedBar(stringResource(R.string.ui_paid), persons.map { it.paid }, persons.map { personColor(it.member == meKey) })
        StackedBar(stringResource(R.string.ui_consumed), persons.map { it.consumed }, persons.map { personColor(it.member == meKey) })
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            persons.forEach { p ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(12.dp).clip(CircleShape).background(personColor(p.member == meKey)))
                    Text(names[p.member] ?: p.member, Modifier.weight(1f).padding(start = 10.dp), color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
                    Text(stringResource(R.string.ui_paid_amount, MoneyFormat.cents(p.paid, currency)), color = Jarvis.TextMuted, style = Tnum.merge(MaterialTheme.typography.bodySmall))
                }
            }
        }
    }
}

@Composable
private fun StackedBar(label: String, values: List<Long>, colors: List<Color>) {
    val total = values.sumOf { it.coerceAtLeast(0) }.coerceAtLeast(1)
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        Canvas(Modifier.fillMaxWidth().height(14.dp)) {
            drawRoundRect(Jarvis.SurfaceStrong, Offset.Zero, size, CornerRadius(7.dp.toPx()))
            var x = 0f
            values.forEachIndexed { i, v ->
                val w = size.width * v.coerceAtLeast(0) / total
                if (w > 0f) drawRoundRect(colors[i], Offset(x, 0f), Size((w - 2.dp.toPx()).coerceAtLeast(1f), size.height), CornerRadius(7.dp.toPx()))
                x += w
            }
        }
    }
}

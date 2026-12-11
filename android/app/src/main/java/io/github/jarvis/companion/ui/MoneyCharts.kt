package io.github.jarvis.companion.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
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
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.gestures.detectTapGestures
import io.github.jarvis.companion.data.MoneyBucket
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.data.MoneyPerson
import java.time.YearMonth
import kotlin.math.abs

/** Digits of equal width so amounts line up in columns. */
val Tnum = TextStyle(fontFeatureSettings = "tnum")

private val PALETTE = listOf(
    Color(0xFF4CC9F0), Color(0xFF5BE3A1), Color(0xFFFFC857), Color(0xFFFF8FA3),
    Color(0xFFB69CFF), Color(0xFFFF9E57), Color(0xFF7FD6C2), Color(0xFF9DB4C0),
)

/** Stable colour per category name (shared by chips, rows and the donut). */
fun categoryColor(name: String): Color = PALETTE[abs(name.lowercase().hashCode()) % (PALETTE.size - 1)]

@Composable
fun CategoryDot(name: String, size: Int = 10) {
    Box(Modifier.size(size.dp).clip(CircleShape).background(categoryColor(name)))
}

/** Donut of the top 6 categories plus "other"; legend underneath. */
@Composable
fun CategoryDonut(rows: List<MoneyBucket>, currency: String) {
    val pos = rows.filter { it.sumCents > 0 }
    if (pos.isEmpty()) { Text("No spending in this period.", color = Jarvis.TextMuted); return }
    val top = pos.take(6)
    val otherSum = pos.drop(6).sumOf { it.sumCents }
    val slices = top.mapIndexed { i, b -> Triple(MoneyFormat.category(b.key), b.sumCents, PALETTE[i]) } +
        (if (otherSum > 0) listOf(Triple("Other", otherSum, PALETTE.last())) else emptyList())
    val total = slices.sumOf { it.second }.coerceAtLeast(1)
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Box(Modifier.size(132.dp), contentAlignment = Alignment.Center) {
            Canvas(Modifier.size(132.dp)) {
                val stroke = 22.dp.toPx()
                val d = size.minDimension - stroke
                var start = -90f
                slices.forEach { (_, v, c) ->
                    val sweep = 360f * v / total
                    drawArc(c, start, (sweep - 1.5f).coerceAtLeast(0.5f), false, Offset(stroke / 2, stroke / 2), Size(d, d), style = Stroke(stroke, cap = StrokeCap.Butt))
                    start += sweep
                }
            }
            Text(MoneyFormat.cents(total, currency), style = Tnum.copy(fontSize = 12.sp), color = Jarvis.Text, textAlign = TextAlign.Center, modifier = Modifier.padding(26.dp))
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            slices.forEach { (n, v, c) ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(10.dp).clip(CircleShape).background(c))
                    Text(n, Modifier.weight(1f).padding(start = 8.dp), color = Jarvis.Text, maxLines = 1, style = MaterialTheme.typography.bodySmall)
                    Text(MoneyFormat.cents(v, currency), color = Jarvis.TextMuted, style = Tnum.merge(MaterialTheme.typography.bodySmall))
                }
            }
        }
    }
}

/** Last 12 months as bars; tapping a bar reports its `YYYY-MM`. */
@Composable
fun MonthBars(rows: List<MoneyBucket>, selected: String?, onPick: (String?) -> Unit) {
    val now = YearMonth.now()
    val months = (11 downTo 0).map { now.minusMonths(it.toLong()).toString() }
    val byKey = rows.associate { it.key to it.sumCents }
    val values = months.map { (byKey[it] ?: 0L).coerceAtLeast(0) }
    val max = (values.maxOrNull() ?: 0L).coerceAtLeast(1)
    Column {
        Canvas(
            Modifier.fillMaxWidth().height(120.dp).pointerInput(months, selected) {
                detectTapGestures { p ->
                    val i = (p.x / (size.width / months.size)).toInt().coerceIn(0, months.lastIndex)
                    onPick(if (months[i] == selected) null else months[i])
                }
            },
        ) {
            val slot = size.width / months.size
            val bar = slot * 0.62f
            // baseline
            drawLine(Jarvis.BorderSoft, Offset(0f, size.height), Offset(size.width, size.height), 1.dp.toPx())
            values.forEachIndexed { i, v ->
                val h = (size.height - 4.dp.toPx()) * v / max
                val isSel = months[i] == selected
                val c = if (selected == null || isSel) Jarvis.Accent else Jarvis.Accent.copy(alpha = 0.35f)
                drawRoundRect(c, Offset(i * slot + (slot - bar) / 2, size.height - h), Size(bar, h.coerceAtLeast(if (v > 0) 2.dp.toPx() else 0f)), CornerRadius(3.dp.toPx()))
            }
        }
        Row(Modifier.fillMaxWidth().padding(top = 4.dp)) {
            months.forEach { m ->
                Text(
                    MoneyFormat.monthShort(m).take(1), Modifier.weight(1f), textAlign = TextAlign.Center,
                    color = if (m == selected) Jarvis.Accent else Jarvis.TextMuted, style = MaterialTheme.typography.labelSmall,
                )
            }
        }
        val pick = selected ?: months.last()
        Text(
            "${MoneyFormat.monthShort(pick)} ${pick.take(4)}: ${MoneyFormat.cents(byKey[pick] ?: 0)}" + if (selected != null) " · tap again to clear" else " · tap a bar to filter",
            Modifier.padding(top = 4.dp), color = Jarvis.TextMuted, style = Tnum.merge(MaterialTheme.typography.bodySmall),
        )
    }
}

/** Paid vs consumed per person as two horizontal bars each. */
@Composable
fun PersonBars(persons: List<MoneyPerson>, names: Map<String, String>, currency: String) {
    val max = persons.maxOfOrNull { maxOf(it.paid, it.consumed) }?.coerceAtLeast(1) ?: 1
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        persons.forEach { p ->
            Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(names[p.member] ?: p.member, color = Jarvis.Text, style = MaterialTheme.typography.titleSmall)
                Bar("Paid", p.paid, max, Jarvis.Accent, currency)
                Bar("Consumed", p.consumed, max, Jarvis.Warn, currency)
            }
        }
    }
}

@Composable
private fun Bar(label: String, v: Long, max: Long, c: Color, currency: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.size(width = 72.dp, height = 18.dp), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
        Canvas(Modifier.weight(1f).height(10.dp)) {
            drawRoundRect(Jarvis.SurfaceStrong, Offset.Zero, size, CornerRadius(5.dp.toPx()))
            drawRoundRect(c, Offset.Zero, Size(size.width * (v.coerceAtLeast(0).toFloat() / max), size.height), CornerRadius(5.dp.toPx()))
        }
        Text(MoneyFormat.cents(v, currency), Modifier.padding(start = 8.dp), color = Jarvis.Text, style = Tnum.merge(MaterialTheme.typography.bodySmall))
    }
}

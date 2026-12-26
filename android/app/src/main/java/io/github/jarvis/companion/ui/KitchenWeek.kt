package io.github.jarvis.companion.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.MealDay
import io.github.jarvis.companion.data.MealOption
import io.github.jarvis.companion.data.MealPlan
import io.github.jarvis.companion.data.MealPlanLogic
import java.time.LocalDate

private fun weekdayRes(wd: String) = when (wd) {
    "mon" -> R.string.ui_week_mon
    "tue" -> R.string.ui_week_tue
    "wed" -> R.string.ui_week_wed
    "thu" -> R.string.ui_week_thu
    "fri" -> R.string.ui_week_fri
    "sat" -> R.string.ui_week_sat
    else -> R.string.ui_week_sun
}

@Composable
private fun cookLabel(cook: String, day: MealDay?, partner: String?): String = when (cook) {
    "admin" -> day?.takeIf { it.cook == "admin" }?.cookName?.ifBlank { null } ?: stringResource(R.string.ui_week_cook_me)
    "partner" -> partner ?: stringResource(R.string.ui_week_cook_partner)
    "together" -> stringResource(R.string.ui_week_cook_together)
    else -> stringResource(R.string.ui_week_cook_out)
}

@Composable
private fun dayTitle(d: MealDay): String = when (d.kind) {
    "recipe" -> d.recipe?.title ?: stringResource(R.string.ui_week_free)
    "leftovers" -> stringResource(R.string.ui_week_leftovers)
    "out" -> stringResource(R.string.ui_week_out)
    else -> stringResource(R.string.ui_week_free)
}

@Composable
private fun optionTitle(o: MealOption): String = o.title.ifBlank {
    stringResource(if (o.kind == "out") R.string.ui_week_out else if (o.kind == "leftovers") R.string.ui_week_leftovers else R.string.ui_week_free)
}

/** Kitchen → Week: the days with recipe, cook, missing count; tap opens the day sheet. */
fun LazyListScope.weekTab(ui: MealPlanUi, week: MealPlanController, today: LocalDate = LocalDate.now()) {
    val plan = ui.plan
    if (plan == null) {
        item(key = "w-empty") {
            GlassCard(Modifier.fillMaxWidth(), padding = 12.dp) {
                Text(ui.hint ?: stringResource(if (ui.loaded) R.string.ui_week_none else R.string.ui_week_loading), color = Jarvis.Text)
                Row(Modifier.padding(top = 8.dp)) { Pill(stringResource(R.string.ui_week_propose), strong = true, enabled = !ui.busy) { week.propose() } }
            }
        }
        return
    }
    item(key = "w-head") {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                MonoLabel(MealPlanLogic.range(plan.week, plan.end) + " · " + stringResource(if (plan.accepted) R.string.ui_week_accepted else R.string.ui_week_proposed))
                budgetLine(plan)?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = if (MealPlanLogic.budget(plan.budget) == MealPlanLogic.Budget.OVER) Jarvis.Warn else Jarvis.TextMuted) }
            }
            Pill(stringResource(R.string.ui_week_regenerate), enabled = !ui.busy) { week.propose(regenerate = true) }
        }
    }
    ui.notice?.let { n ->
        item(key = "w-notice") { GlassCard(Modifier.fillMaxWidth(), padding = 10.dp, border = Jarvis.Border, onClick = week::dismissNotice) { Text(n, color = Jarvis.Text, style = MaterialTheme.typography.bodySmall) } }
    }
    items(plan.days, key = { "w${it.date}" }) { d -> DayRow(d, plan, today) { week.openDay(d.date) } }
    plan.hint?.let { h -> item(key = "w-hint") { Text(h, color = Jarvis.Warn, style = MaterialTheme.typography.bodySmall) } }
    item(key = "w-actions") {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (!plan.accepted) Pill(stringResource(R.string.ui_week_accept), strong = true, enabled = !ui.busy) { week.showAccept(true) }
            else if (plan.missingOpen > 0) Pill(stringResource(R.string.ui_week_add_n, plan.missingOpen), strong = true, enabled = !ui.busy) { week.addMissing() }
        }
    }
}

@Composable
private fun budgetLine(plan: MealPlan): String? {
    val b = plan.budget ?: return null
    val est = "%.0f".format(b.estimateEur)
    return when (MealPlanLogic.budget(b)) {
        MealPlanLogic.Budget.UNDER -> stringResource(R.string.ui_week_budget_under, est, "%.0f".format(b.limitEur ?: 0.0))
        MealPlanLogic.Budget.OVER -> stringResource(R.string.ui_week_budget_over, est, "%.0f".format(b.limitEur ?: 0.0))
        else -> stringResource(R.string.ui_week_budget, est)
    }
}

@Composable
private fun DayRow(d: MealDay, plan: MealPlan, today: LocalDate, onClick: () -> Unit) {
    val isToday = MealPlanLogic.isToday(d, today)
    val past = MealPlanLogic.isPast(d, today)
    GlassCard(Modifier.fillMaxWidth(), padding = 12.dp, border = if (isToday) Jarvis.Accent else Jarvis.BorderSoft, onClick = onClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(weekdayRes(d.weekday)).uppercase(), Modifier.width(40.dp), style = Jarvis.Label, color = if (isToday) Jarvis.Accent else Jarvis.TextMuted)
            Column(Modifier.weight(1f)) {
                Text(
                    dayTitle(d),
                    style = MaterialTheme.typography.titleSmall,
                    color = if (past || d.cooked || d.kind == "free") Jarvis.TextMuted else Jarvis.Text,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                val l = MealPlanLogic.line(d)
                val parts = listOfNotNull(
                    l.timeMin?.let { stringResource(R.string.ui_week_min, it) },
                    l.reason,
                    l.missing.takeIf { it > 0 }?.let { stringResource(R.string.ui_week_missing, it) },
                    if (d.cooked) stringResource(R.string.ui_week_cooked) else null,
                )
                if (parts.isNotEmpty()) Text(parts.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = if (l.missing > 0) Jarvis.Warn else Jarvis.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (d.options.isNotEmpty()) Text(stringResource(R.string.ui_week_also, d.options.map { optionTitle(it) }.joinToString(", ")), style = MaterialTheme.typography.bodySmall, color = Jarvis.Accent, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            Column(horizontalAlignment = Alignment.End) {
                if (d.kind != "out") Chip(cookLabel(d.cook, d, plan.partner))
                d.partner?.let { p -> Text(partnerMark(p, plan.partner), style = Jarvis.Label, color = if (p == "yes") Jarvis.Ok else Jarvis.TextMuted, modifier = Modifier.padding(top = 4.dp)) }
            }
        }
    }
}

@Composable
private fun partnerMark(state: String, partner: String?): String {
    val who = partner ?: stringResource(R.string.ui_week_cook_partner)
    return when (state) {
        "yes" -> "$who ✓"
        "no" -> "$who ✗"
        "away" -> stringResource(R.string.ui_week_partner_away, who)
        else -> "$who ?"
    }
}

@Composable
private fun Chip(text: String) {
    val color = Jarvis.TextMuted
    Text(text, Modifier.clip(Jarvis.Pill).background(color.copy(alpha = 0.12f)).padding(horizontal = 10.dp, vertical = 4.dp), style = Jarvis.Label, color = color, maxLines = 1)
}

/** Day detail: why, what is missing, who cooks, swap / alternatives, leftovers / out / free, cooked, ask the partner. */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun MealDaySheet(ui: MealPlanUi, week: MealPlanController, openRecipe: (Int) -> Unit, today: LocalDate = LocalDate.now()) {
    val plan = ui.plan ?: return
    val d = plan.days.firstOrNull { it.date == ui.open } ?: return
    val editable = MealPlanLogic.editable(d, today)
    ModalBottomSheet(onDismissRequest = week::closeDay, containerColor = Jarvis.Panel) {
        Column(Modifier.padding(horizontal = 16.dp).padding(bottom = 24.dp).heightIn(max = 640.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            MonoLabel(stringResource(weekdayRes(d.weekday)) + " · " + d.date)
            Text(dayTitle(d), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            val meta = listOfNotNull(
                d.recipe?.timeMin?.takeIf { d.kind == "recipe" }?.let { stringResource(R.string.ui_week_min, it) },
                d.servings?.let { stringResource(R.string.ui_week_servings, it) },
            )
            if (meta.isNotEmpty()) Text(meta.joinToString(" · "), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            if (d.options.isNotEmpty()) {
                MonoLabel(stringResource(R.string.ui_week_choose))
                Pill(stringResource(R.string.ui_week_keep, dayTitle(d)), strong = true, enabled = !ui.busy) { week.choose(d.date, null) }
                d.options.forEach { o ->
                    Pill(if (o.by.isBlank()) optionTitle(o) else stringResource(R.string.ui_week_option_by, optionTitle(o), o.by), enabled = !ui.busy) { week.choose(d.date, o.id) }
                }
            }
            if (d.reasons.isNotEmpty()) {
                MonoLabel(stringResource(R.string.ui_week_why))
                d.reasons.forEach { Text("• $it", style = MaterialTheme.typography.bodySmall, color = Jarvis.Text) }
            }
            if (d.missing.isNotEmpty()) {
                MonoLabel(stringResource(R.string.ui_week_missing, d.missing.size))
                d.missing.forEach { m -> Text("✗ ${m.name} ${KitchenFormat.qty(m.qty, m.unit)}".trim(), style = MaterialTheme.typography.bodySmall, color = Jarvis.Warn) }
            }
            d.similar.forEach { s -> Text("${s.want} ${stringResource(R.string.ui_similar_have, s.have)}", style = MaterialTheme.typography.bodySmall, color = Jarvis.Accent) }
            if (editable) {
                MonoLabel(stringResource(R.string.ui_week_who_cooks))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    MealPlanLogic.cookOptions(plan.partner != null).forEach { c ->
                        Pill(cookLabel(c, d, plan.partner), strong = d.cook == c, enabled = !ui.busy) { week.setCook(d.date, c) }
                    }
                }
                MonoLabel(stringResource(R.string.ui_week_swap_title))
                if (ui.alternativesLoading) Text(stringResource(R.string.ui_week_loading), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                ui.alternatives.forEach { a ->
                    GlassCard(Modifier.fillMaxWidth(), padding = 10.dp, onClick = { week.pick(d.date, a.recipe.id) }) {
                        Text(a.recipe.title, color = Jarvis.Text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        val sub = listOfNotNull(
                            a.recipe.timeMin?.let { stringResource(R.string.ui_week_min, it) },
                            if (a.missingCount == 0) stringResource(R.string.ui_week_all_there) else stringResource(R.string.ui_week_missing, a.missingCount),
                            a.reasons.firstOrNull(),
                        )
                        Text(sub.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 1)
                    }
                }
                val targets = MealPlanLogic.swapTargets(plan, d, today)
                if (targets.isNotEmpty()) {
                    MonoLabel(stringResource(R.string.ui_week_swap_with))
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        targets.forEach { t -> Pill(stringResource(weekdayRes(t.weekday)), enabled = !ui.busy) { week.swapWith(d.date, t.date) } }
                    }
                }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (d.kind != "out") Pill(stringResource(R.string.ui_week_out), enabled = !ui.busy) { week.setKind(d.date, "out") }
                    if (d.kind != "leftovers") Pill(stringResource(R.string.ui_week_leftovers), enabled = !ui.busy) { week.setKind(d.date, "leftovers") }
                    if (d.kind != "free") Pill(stringResource(R.string.ui_week_free), enabled = !ui.busy) { week.setKind(d.date, "free") }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 4.dp)) {
                if (MealPlanLogic.canMarkCooked(d, today)) Pill(stringResource(R.string.ui_cooked), strong = true, enabled = !ui.busy) { week.cooked(d.date) }
                if (MealPlanLogic.canAsk(plan, d, today)) Pill(stringResource(R.string.ui_week_ask, plan.partner ?: ""), enabled = !ui.busy) { week.ask(d.date) }
                d.recipe?.takeIf { d.kind == "recipe" }?.let { r -> Pill(stringResource(R.string.ui_week_open_recipe)) { openRecipe(r.id) } }
            }
        }
    }
}

/** Accept: the missing items (one confirm), the budget hint, "Accept & add N" / "Accept only". */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MealAcceptSheet(ui: MealPlanUi, week: MealPlanController) {
    val plan = ui.plan ?: return
    if (!ui.accepting) return
    val add = MealPlanLogic.toAdd(plan)
    ModalBottomSheet(onDismissRequest = { week.showAccept(false) }, containerColor = Jarvis.Panel) {
        Column(Modifier.padding(horizontal = 16.dp).padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(R.string.ui_week_accept_title), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            Text(
                if (add.isEmpty()) stringResource(R.string.ui_week_nothing_missing) else stringResource(R.string.ui_week_accept_body, add.size),
                color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall,
            )
            add.forEach { m ->
                Row {
                    Text("✓ ${m.name} ${KitchenFormat.qty(m.qty, m.unit)}".trim(), Modifier.weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.bodySmall)
                    Text(m.days.mapNotNull { day -> plan.days.firstOrNull { it.date == day }?.weekday }.joinToString(", ") { it.replaceFirstChar(Char::uppercase) }, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                }
            }
            plan.missing.filter { it.onList }.takeIf { it.isNotEmpty() }?.let { on ->
                Text(stringResource(R.string.ui_week_on_list, on.joinToString(", ") { it.name }), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
            }
            budgetLine(plan)?.let { Text(it, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 8.dp)) {
                if (add.isNotEmpty()) Pill(stringResource(R.string.ui_week_accept_add, add.size), strong = true, enabled = !ui.busy) { week.accept(addMissing = true) }
                Pill(stringResource(R.string.ui_week_accept_only), strong = add.isEmpty(), enabled = !ui.busy) { week.accept(addMissing = false) }
            }
        }
    }
}

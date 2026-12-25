package io.github.jarvis.companion.widget

import io.github.jarvis.companion.R
import android.content.Context
import android.content.Intent
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.clickable
import androidx.glance.appwidget.CheckBox
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.lazy.LazyColumn
import androidx.glance.appwidget.lazy.items
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.size
import androidx.glance.layout.padding
import androidx.glance.layout.width
import androidx.glance.semantics.contentDescription
import androidx.glance.semantics.semantics
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextAlign
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.data.BackgroundSends
import io.github.jarvis.companion.data.KitchenParse
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.ShoppingOffline
import io.github.jarvis.companion.data.parseHome
import io.github.jarvis.companion.data.parseToday
import io.github.jarvis.companion.location.Uploader
import kotlinx.coroutines.delay
import org.json.JSONObject

private val WARN = ColorProvider(Color(0xFFD84315))

private fun goTo(ctx: Context, tab: String) =
    Intent(ctx, MainActivity::class.java).setAction(MainActivity.ACTION_GOTO).putExtra(MainActivity.EXTRA_TAB, tab)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

private fun quickAdd(ctx: Context) =
    Intent(ctx, MainActivity::class.java).setAction(MainActivity.ACTION_ASK)
        .putExtra(MainActivity.EXTRA_PREFILL, "Add to shopping list: ")
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

private fun small(color: ColorProvider, bold: Boolean = false, size: Int = 13) =
    TextStyle(fontSize = size.sp, fontWeight = if (bold) FontWeight.Medium else FontWeight.Normal, color = color)

@Composable
private fun Card(modifier: GlanceModifier = GlanceModifier, content: @Composable androidx.glance.layout.ColumnScope.() -> Unit) {
    Column(
        modifier.fillMaxSize().background(GlanceTheme.colors.widgetBackground).cornerRadius(16.dp).padding(10.dp),
    ) { content() }
}

@Composable
private fun Hint(text: String) = Text(text, style = small(GlanceTheme.colors.onSurfaceVariant), maxLines = 3)

// ---- Shopping list ----

class ShoppingWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { Content() } }
    }

    @Composable
    private fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val store = WidgetStore.get(ctx)
        val raw = store.feed(WidgetStore.FEED_SHOPPING)
        val items = raw?.let { runCatching { KitchenParse.shopping(JSONObject(it)) }.getOrNull() }
        Card {
            Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    if (items == null || items.isEmpty()) L(R.string.ui_tab_shopping) else L(R.string.ui_tab_shopping) + " · ${items.size}",
                    modifier = GlanceModifier.defaultWeight().clickable(actionStartActivity(goTo(ctx, "shopping"))),
                    style = TextStyle(fontWeight = FontWeight.Bold, fontSize = 14.sp, color = GlanceTheme.colors.onSurface),
                    maxLines = 1,
                )
                val add = L(R.string.w_add_item)
                Box(
                    GlanceModifier.size(48.dp).clickable(actionStartActivity(quickAdd(ctx))).semantics { contentDescription = add },
                    contentAlignment = Alignment.Center,
                ) { Text("+", style = TextStyle(fontWeight = FontWeight.Bold, fontSize = 22.sp, color = GlanceTheme.colors.primary)) }
            }
            asOf(WidgetStore.FEED_SHOPPING)?.let { Text(it, style = small(GlanceTheme.colors.onSurfaceVariant, size = 11), maxLines = 1) }
            when {
                store.feedOff(WidgetStore.FEED_SHOPPING) -> Hint(L(R.string.w_kitchen_off))
                items == null -> Hint(L(R.string.w_load_list))
                items.isEmpty() -> Text(L(R.string.w_all_done), style = small(GlanceTheme.colors.primary, bold = true, size = 15))
                else -> {
                    val lines = WidgetLogic.shopLines(items, store.instanceName, MAX_ITEMS)
                    LazyColumn(GlanceModifier.fillMaxWidth().defaultWeight()) { items(lines, { it.id.toLong() }) { l ->
                        Row(GlanceModifier.fillMaxWidth().height(48.dp), verticalAlignment = Alignment.CenterVertically) {
                            CheckBox(false, actionRunCallback<CheckShoppingAction>(actionParametersOf(ITEM to l.id)), GlanceModifier.size(48.dp))
                            Column(GlanceModifier.defaultWeight()) {
                                Text(
                                    listOf(l.name, l.qty).filter { it.isNotEmpty() }.joinToString(" · "),
                                    style = small(GlanceTheme.colors.onSurface),
                                    maxLines = 1,
                                )
                                l.by?.let { Text(it, style = small(GlanceTheme.colors.primary, size = 10), maxLines = 1) }
                            }
                        }
                    } }
                }
            }
        }
    }

    companion object {
        private const val MAX_ITEMS = 60
        val ITEM = ActionParameters.Key<Int>("item")
    }
}

/** Ticks one entry off through the kitchen API; the row vanishes at once. Without a connection the tick waits in the outbox; a refusal brings the row back. */
class CheckShoppingAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[ShoppingWidget.ITEM] ?: return
        val store = WidgetStore.get(context)
        val api = Uploader.api(context) ?: return
        var name = ""
        store.feed(WidgetStore.FEED_SHOPPING)?.let { raw ->
            runCatching {
                val o = JSONObject(raw)
                name = KitchenParse.shopping(o).firstOrNull { it.id == id }?.text.orEmpty()
                val kept = org.json.JSONArray()
                val arr = o.getJSONArray("items")
                for (i in 0 until arr.length()) if (arr.getJSONObject(i).optInt("id") != id) kept.put(arr.get(i))
                store.saveFeed(WidgetStore.FEED_SHOPPING, o.put("items", kept).toString())
            }
        }
        WidgetWork.redraw(context)
        try {
            store.saveFeed(WidgetStore.FEED_SHOPPING, api.rawShoppingAction(JSONObject().put("action", "check").put("id", id)))
            WidgetWork.redraw(context)
        } catch (e: Exception) {
            if (OfflineLogic.isOffline(e)) {
                val op = ShoppingOffline.edit(ShoppingOffline.CHECK, id, name)
                BackgroundSends.keep(context, QueuedOp(ShoppingOffline.editId(ShoppingOffline.CHECK, id), QueuedOp.SHOP_EDIT, op.toString(), System.currentTimeMillis()))
            } else WidgetWork.refreshNow(context, force = false)
        }
    }
}

class ShoppingReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ShoppingWidget()
}

// ---- Today ----

class TodayWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { Content() } }
    }

    @Composable
    private fun Content() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val store = WidgetStore.get(ctx)
        val data = store.feed(WidgetStore.FEED_TODAY)?.let { runCatching { parseToday(JSONObject(it)) }.getOrNull() }
        val commute = store.feed(WidgetStore.FEED_COMMUTE)?.let { runCatching { parseCommute(JSONObject(it)) }.getOrNull() }
        val nowHm = java.time.LocalTime.now().let { "%02d:%02d".format(it.hour, it.minute) }
        val open = goTo(ctx, "today")
        GlassCard(GlanceModifier.clickable(actionStartActivity(open))) {
            when {
                store.feedOff(WidgetStore.FEED_TODAY) -> Hint(L(R.string.w_today_off))
                data == null -> Hint(L(R.string.w_load_today))
                CommuteFormat.show(commute, nowHm) -> CommuteLayout(commute!!, data, nowHm)
                else -> Column(GlanceModifier.fillMaxWidth()) {
                    Text(listOfNotNull(L(R.string.sec_today_title), asOf(WidgetStore.FEED_TODAY)).joinToString(" · "), style = Glass.mono(Glass.accent, 12), maxLines = 1)
                    Spacer(GlanceModifier.height(2.dp))
                    val rows = WidgetLogic.todayRows(data.items)
                    if (rows.isEmpty()) Text(L(R.string.w_nothing_more), style = Glass.t(Glass.accent, 14, bold = true))
                    rows.forEach { i -> TodayRow(i) }
                }
            }
        }
    }

    @Composable
    private fun TodayRow(i: io.github.jarvis.companion.data.TodayItem) {
        Row(GlanceModifier.fillMaxWidth().padding(vertical = 2.dp)) {
            Text(WidgetLogic.todayTime(i), modifier = GlanceModifier.width(46.dp), style = Glass.mono(Glass.accent, 12), maxLines = 1)
            Column {
                Text(i.title, style = Glass.t(Glass.text, 13, bold = true), maxLines = 1)
                val d = WidgetLogic.todayDetail(i)
                if (d.isNotEmpty()) Text(d, style = Glass.t(if (WidgetLogic.todayAlert(i)) Glass.warn else Glass.muted, 11), maxLines = 1)
            }
        }
    }

    /** Weekday morning: car line, next train, divider, next appointment. */
    @Composable
    private fun CommuteLayout(c: CommuteData, data: io.github.jarvis.companion.data.TodayData, nowHm: String) {
        Column(GlanceModifier.fillMaxWidth()) {
            c.car?.let { car ->
                Row(GlanceModifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("🚗", modifier = GlanceModifier.width(24.dp), style = Glass.t(Glass.text, 14))
                    Text(CommuteFormat.carLine(car, strs()), modifier = GlanceModifier.defaultWeight(), style = Glass.t(Glass.text, 14, bold = true), maxLines = 1)
                    CommuteFormat.leaveChip(car, strs())?.let { Chip(it) }
                }
            }
            CommuteFormat.nextTrain(c.trains, nowHm)?.let { t ->
                val (chip, alert) = CommuteFormat.trainChip(t, strs())
                Row(GlanceModifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("🚆", modifier = GlanceModifier.width(24.dp), style = Glass.t(Glass.text, 14))
                    Text(CommuteFormat.trainLine(t), modifier = GlanceModifier.defaultWeight(), style = Glass.t(Glass.text, 14, bold = true), maxLines = 1)
                    Chip(chip, if (alert) "warn" else "ok")
                }
            }
            Spacer(GlanceModifier.height(6.dp))
            Divider()
            Spacer(GlanceModifier.height(6.dp))
            val next = CommuteFormat.nextAppointment(data.items)
            if (next != null) TodayRow(next) else Text(L(R.string.w_no_appts), style = Glass.t(Glass.muted, 12))
        }
    }
}

class TodayReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TodayWidget()
}

// ---- Home scenes ----

class ScenesWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val widgetId = GlanceAppWidgetManager(context).getAppWidgetId(id)
        provideContent { GlanceTheme { Content(widgetId) } }
    }

    @Composable
    private fun Content(widgetId: Int) {
        currentState(STAMP)
        val ctx = LocalContext.current
        val store = WidgetStore.get(ctx)
        val home = store.feed(WidgetStore.FEED_HOME)?.let { runCatching { parseHome(JSONObject(it)) }.getOrNull() }
        val open = actionStartActivity(goTo(ctx, "home"))
        val frame = GlanceModifier.fillMaxSize().background(GlanceTheme.colors.widgetBackground).cornerRadius(16.dp)
            .padding(6.dp).clickable(open)
        if (home == null || store.feedOff(WidgetStore.FEED_HOME)) {
            Box(frame, contentAlignment = Alignment.CenterStart) {
                Hint(if (store.feedOff(WidgetStore.FEED_HOME)) L(R.string.w_home_off) else L(R.string.w_load_scenes))
            }
            return
        }
        val width = LocalSize.current.width.value.toInt()
        val scenes = WidgetLogic.selectScenes(WidgetLogic.scenes(home), store.scenesFor(widgetId)).take(WidgetLogic.sceneSlots(width))
        val pressed = store.pressed
        Row(frame, verticalAlignment = Alignment.CenterVertically) {
            scenes.forEach { s ->
                SceneButton(s.name, pressed?.takeIf { it.first == s.id }?.second, actionRunCallback<SceneAction>(actionParametersOf(SCENE to s.id)))
            }
            SceneButton(L(R.string.w_all_off), pressed?.takeIf { it.first == ALL_OFF }?.second, actionRunCallback<SceneAction>(actionParametersOf(SCENE to ALL_OFF)), quiet = true)
        }
    }

    @Composable
    private fun androidx.glance.layout.RowScope.SceneButton(label: String, state: String?, action: androidx.glance.action.Action, quiet: Boolean = false) {
        val bg = when (state) {
            "busy" -> GlanceTheme.colors.primary
            "ok" -> GlanceTheme.colors.tertiaryContainer
            "fail" -> WARN
            else -> if (quiet) GlanceTheme.colors.secondaryContainer else GlanceTheme.colors.primaryContainer
        }
        val fg = when (state) {
            "busy" -> GlanceTheme.colors.onPrimary
            "ok" -> GlanceTheme.colors.onTertiaryContainer
            "fail" -> ColorProvider(Color.White)
            else -> if (quiet) GlanceTheme.colors.onSecondaryContainer else GlanceTheme.colors.onPrimaryContainer
        }
        Box(
            GlanceModifier.defaultWeight().fillMaxHeight().padding(horizontal = 2.dp, vertical = 2.dp),
            contentAlignment = Alignment.Center,
        ) {
            Box(
                GlanceModifier.fillMaxSize().background(bg).cornerRadius(14.dp).clickable(action).padding(horizontal = 3.dp),
                contentAlignment = Alignment.Center,
            ) {
                val text = when (state) {
                    "busy" -> "…"
                    "ok" -> "✓"
                    "fail" -> "!"
                    else -> label
                }
                Text(text, style = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.Medium, color = fg, textAlign = TextAlign.Center), maxLines = 2)
            }
        }
    }

    companion object {
        val SCENE = ActionParameters.Key<String>("scene")
        const val ALL_OFF = "all-off"
    }
}

/** Fires a scene (or "All off") directly through `POST /home` without opening the app; the button shows busy → ✓ / !. */
class SceneAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val id = parameters[ScenesWidget.SCENE] ?: return
        val store = WidgetStore.get(context)
        val api = Uploader.api(context) ?: return
        store.pressed = id to "busy"
        WidgetWork.redraw(context)
        val outcome = try {
            val body = if (id == ScenesWidget.ALL_OFF) {
                val all = store.feed(WidgetStore.FEED_HOME)?.let { parseHome(JSONObject(it)).allGroupedLight }
                    ?: throw IllegalStateException("no home state")
                JSONObject().put("action", "light").put("type", "grouped_light").put("id", all).put("on", false)
            } else {
                JSONObject().put("action", "scene").put("id", id)
            }
            api.homeAction(body)
            "ok"
        } catch (e: Exception) {
            "fail"
        }
        store.pressed = id to outcome
        WidgetWork.redraw(context)
        delay(1_800)
        store.pressed = null
        WidgetWork.redraw(context)
    }
}

class ScenesReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ScenesWidget()

    override fun onDeleted(context: Context, appWidgetIds: IntArray) {
        super.onDeleted(context, appWidgetIds)
        appWidgetIds.forEach { WidgetStore.get(context).forgetScenes(it) }
    }
}

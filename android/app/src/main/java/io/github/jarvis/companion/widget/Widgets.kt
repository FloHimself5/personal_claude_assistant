package io.github.jarvis.companion.widget

import android.content.Context
import android.content.Intent
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.action.ActionParameters
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.size
import androidx.glance.layout.padding
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import androidx.glance.LocalContext
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R

internal val STAMP = longPreferencesKey("stamp")
private val ALERT = ColorProvider(Color(0xFFD84315))

/** Data for a widget composition; re-read whenever [WidgetWork.redraw] bumps the per-widget stamp. */
@Composable
private fun widgetData(): Triple<WidgetData?, Long, String?> {
    currentState(STAMP) // subscribe: a new stamp recomposes with fresh data
    val store = WidgetStore.get(LocalContext.current)
    return Triple(store.data(), store.fetchedAt, store.error)
}

internal fun openApp(ctx: Context, action: String = MainActivity.ACTION_ASK, say: String? = null) =
    Intent(ctx, MainActivity::class.java).setAction(action).apply { say?.let { putExtra(MainActivity.EXTRA_SAY, it) } }
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

class RefreshAction : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        WidgetWork.refreshNow(context)
    }
}

@Composable
private fun Frame(title: String, updated: String, content: @Composable () -> Unit) {
    Column(
        GlanceModifier.fillMaxSize().background(GlanceTheme.colors.widgetBackground).cornerRadius(16.dp).padding(12.dp),
    ) {
        Row(GlanceModifier.fillMaxWidth().clickable(actionRunCallback<RefreshAction>()), verticalAlignment = Alignment.CenterVertically) {
            Text(title, style = TextStyle(fontWeight = FontWeight.Bold, fontSize = 14.sp, color = GlanceTheme.colors.onSurface), maxLines = 1)
        }
        content()
        Spacer(GlanceModifier.height(4.dp))
        Text(
            "$updated · ↻",
            modifier = GlanceModifier.clickable(actionRunCallback<RefreshAction>()),
            style = TextStyle(fontSize = 11.sp, color = GlanceTheme.colors.onSurfaceVariant),
            maxLines = 1,
        )
    }
}

private fun body(color: ColorProvider, bold: Boolean = false) =
    TextStyle(fontSize = 13.sp, fontWeight = if (bold) FontWeight.Medium else FontWeight.Normal, color = color)

/** Base: seeds a first refresh when placed, periodic refresh is scheduled by the receiver. */
abstract class JarvisWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { Content() } }
    }

    @Composable
    abstract fun Content()
}

class NextUpWidget : JarvisWidget() {
    @Composable
    override fun Content() {
        val ctx = LocalContext.current
        val (d, at, err) = widgetData()
        val n = d?.nextUp
        Frame("Next up", WidgetFormat.updated(at, System.currentTimeMillis(), err)) {
            Column(GlanceModifier.fillMaxWidth().clickable(actionStartActivity(openApp(ctx)))) {
                Text(WidgetFormat.nextTitle(n), style = body(GlanceTheme.colors.onSurface, bold = true), maxLines = 1)
                Text(WidgetFormat.nextWhen(n), style = body(GlanceTheme.colors.onSurfaceVariant), maxLines = 1)
                WidgetFormat.leaveLine(n)?.let {
                    Text(it, style = body(if (WidgetFormat.leaveAlert(n)) ALERT else GlanceTheme.colors.primary, bold = true), maxLines = 2)
                }
            }
        }
    }
}

class TodosWidget : JarvisWidget() {
    @Composable
    override fun Content() {
        val ctx = LocalContext.current
        val (d, at, err) = widgetData()
        Frame(WidgetFormat.todosHeader(d), WidgetFormat.updated(at, System.currentTimeMillis(), err)) {
            Column(GlanceModifier.fillMaxWidth().clickable(actionStartActivity(openApp(ctx, MainActivity.ACTION_SAY, "/todos")))) {
                val items = d?.todos.orEmpty()
                if (items.isEmpty()) Text("Nothing open", style = body(GlanceTheme.colors.onSurfaceVariant))
                items.forEach { t ->
                    Text(WidgetFormat.todoLine(t), style = body(if (t.overdue) ALERT else GlanceTheme.colors.onSurface), maxLines = 1)
                }
            }
        }
    }
}

class JobHuntWidget : JarvisWidget() {
    @Composable
    override fun Content() {
        val ctx = LocalContext.current
        val (d, at, err) = widgetData()
        Frame("Job hunt", WidgetFormat.updated(at, System.currentTimeMillis(), err)) {
            Text(
                WidgetFormat.jobLine(d),
                modifier = GlanceModifier.clickable(actionStartActivity(openApp(ctx, MainActivity.ACTION_SAY, "How is my job hunt going?"))),
                style = body(GlanceTheme.colors.onSurface),
                maxLines = 3,
            )
        }
    }
}

/** Bumps every placed widget's state so it recomposes with the stored data. */
internal suspend fun bumpAll(ctx: Context) {
    val m = GlanceAppWidgetManager(ctx)
    val now = System.currentTimeMillis()
    listOf(
        NextUpWidget::class.java, TodosWidget::class.java, JobHuntWidget::class.java,
        ShoppingWidget::class.java, TodayWidget::class.java, ScenesWidget::class.java,
        RoomsWidget::class.java, AgentsWidget::class.java, MessagesWidget::class.java,
        ParkingWidget::class.java, BriefingWidget::class.java,
    ).forEach { cls ->
        m.getGlanceIds(cls).forEach { id -> updateAppWidgetState(ctx, id) { it[STAMP] = now } }
    }
}

abstract class JarvisWidgetReceiver : GlanceAppWidgetReceiver() {
    override fun onEnabled(context: Context) {
        super.onEnabled(context)
        WidgetWork.schedule(context)
        WidgetWork.refreshNow(context, force = false)
    }
}

class NextUpReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = NextUpWidget()
}

class TodosReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TodosWidget()
}

class JobHuntReceiver : JarvisWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = JobHuntWidget()
}

/** Search-bar style widget (like Google's): the bar opens the app on the chat with the keyboard up, the mic starts a voice memo there. */
class AskWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { AskBar() } }
    }

    private fun intent(ctx: Context, action: String) =
        Intent(ctx, MainActivity::class.java).setAction(action)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)

    @Composable
    private fun AskBar() {
        val ctx = LocalContext.current
        Row(
            GlanceModifier.fillMaxSize().padding(horizontal = 6.dp, vertical = 4.dp)
                .background(ImageProvider(R.drawable.bg_glass_pill))
                .clickable(actionStartActivity(intent(ctx, MainActivity.ACTION_ASK))),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Image(ImageProvider(R.drawable.ic_widget_orb_glow), "Jarvis", GlanceModifier.size(44.dp).padding(start = 2.dp))
            Text(
                ctx.getString(R.string.widget_ask_hint),
                modifier = GlanceModifier.defaultWeight().padding(start = 6.dp),
                style = TextStyle(fontSize = 16.sp, color = Glass.muted),
                maxLines = 1,
            )
            Image(
                ImageProvider(R.drawable.ic_mic),
                "Talk to Jarvis",
                GlanceModifier.size(44.dp).padding(10.dp).clickable(actionStartActivity(intent(ctx, MainActivity.ACTION_MEMO))),
                colorFilter = ColorFilter.tint(Glass.accent),
            )
        }
    }
}

class AskReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = AskWidget()
}

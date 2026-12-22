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
import androidx.glance.appwidget.updateAll
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.size
import androidx.glance.layout.padding
import androidx.glance.semantics.contentDescription
import androidx.glance.semantics.semantics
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
        GlanceModifier.fillMaxSize().background(GlanceTheme.colors.widgetBackground).cornerRadius(16.dp).padding(start = 12.dp, bottom = 8.dp),
    ) {
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Column(GlanceModifier.defaultWeight()) {
                Text(title, style = TextStyle(fontWeight = FontWeight.Bold, fontSize = 14.sp, color = GlanceTheme.colors.onSurface), maxLines = 1)
                Text(updated, style = TextStyle(fontSize = 11.sp, color = GlanceTheme.colors.onSurfaceVariant), maxLines = 1)
            }
            RefreshButton()
        }
        Column(GlanceModifier.fillMaxWidth().padding(end = 12.dp)) { content() }
    }
}

/** 48 dp "↻". */
@Composable
private fun RefreshButton() {
    val label = L(R.string.w_refresh)
    Box(
        GlanceModifier.size(48.dp).clickable(actionRunCallback<RefreshAction>()).semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Text("↻", style = TextStyle(fontSize = 20.sp, color = GlanceTheme.colors.primary)) }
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
        Frame(L(R.string.w_next_up), WidgetFormat.updated(at, System.currentTimeMillis(), err != null, strs())) {
            Column(GlanceModifier.fillMaxWidth().clickable(actionStartActivity(openApp(ctx)))) {
                Text(WidgetFormat.nextTitle(n, strs()), style = body(GlanceTheme.colors.onSurface, bold = true), maxLines = 1)
                Text(WidgetFormat.nextWhen(n, strs()), style = body(GlanceTheme.colors.onSurfaceVariant), maxLines = 1)
                WidgetFormat.leaveLine(n, strs())?.let {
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
        Frame(WidgetFormat.todosHeader(d, strs()), WidgetFormat.updated(at, System.currentTimeMillis(), err != null, strs())) {
            Column(GlanceModifier.fillMaxWidth().clickable(actionStartActivity(openApp(ctx, MainActivity.ACTION_SAY, "/todos")))) {
                val items = d?.todos.orEmpty()
                if (items.isEmpty()) Text(L(R.string.w_nothing_open), style = body(GlanceTheme.colors.onSurfaceVariant))
                items.forEach { t ->
                    Text(WidgetFormat.todoLine(t, strs()), style = body(if (t.overdue) ALERT else GlanceTheme.colors.onSurface), maxLines = 1)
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
        Frame(L(R.string.w_job_hunt), WidgetFormat.updated(at, System.currentTimeMillis(), err != null, strs())) {
            Text(
                WidgetFormat.jobLine(d, strs()),
                modifier = GlanceModifier.clickable(actionStartActivity(openApp(ctx, MainActivity.ACTION_SAY, "How is my job hunt going?"))),
                style = body(GlanceTheme.colors.onSurface),
                maxLines = 3,
            )
        }
    }
}

/** Redraws every placed instance with the stored data; the stamp makes a still running composition read it again. */
internal suspend fun GlanceAppWidget.redrawPlaced(ctx: Context) {
    val ids = GlanceAppWidgetManager(ctx).getGlanceIds(javaClass)
    if (ids.isEmpty()) return
    val now = System.currentTimeMillis()
    ids.forEach { id -> updateAppWidgetState(ctx, id) { it[STAMP] = now } }
    updateAll(ctx)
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

package io.github.jarvis.companion.widget

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.glance.appwidget.GlanceAppWidget
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/**
 * Re-renders every widget. After an app update the launcher keeps the OLD RemoteViews (e.g. the Ask widget's mic
 * would still open the app), so this runs on MY_PACKAGE_REPLACED, on app start and after the microphone grant.
 */
object WidgetRefresh {
    /** The widgets that draw data fetched by [WidgetWork]. */
    internal fun data(): List<GlanceAppWidget> = listOf(
        AskWidget(), NextUpWidget(), TodosWidget(), JobHuntWidget(), ShoppingWidget(), TodayWidget(), ScenesWidget(),
        RoomsWidget(), AgentsWidget(), MessagesWidget(), ParkingWidget(), BriefingWidget(), LearnWidget(),
        NeedsYouWidget(), BoardWidget(),
    )

    private fun widgets(): List<GlanceAppWidget> =
        data() + listOf(TalkOrbWidget(), io.github.jarvis.companion.capture.ScanWidget(), io.github.jarvis.companion.capture.CaptureWidget(), io.github.jarvis.companion.money.ExpenseWidget())

    suspend fun allNow(ctx: Context) {
        widgets().forEach { w -> runCatching { w.redrawPlaced(ctx) } }
    }

    /** Fire and forget (off the main thread). */
    fun all(ctx: Context) {
        val app = ctx.applicationContext
        CoroutineScope(Dispatchers.Default).launch { allNow(app) }
    }
}

class WidgetRefreshReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val pending = goAsync()
        CoroutineScope(Dispatchers.Default).launch {
            try {
                WidgetRefresh.allNow(context.applicationContext)
            } finally {
                pending.finish()
            }
        }
    }
}

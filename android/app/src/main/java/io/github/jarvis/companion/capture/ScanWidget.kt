package io.github.jarvis.companion.capture

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.LocalContext
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.provideContent
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.size
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.widget.Glass
import io.github.jarvis.companion.widget.L
import io.github.jarvis.companion.widget.STAMP
import io.github.jarvis.companion.widget.WidgetIcon
import io.github.jarvis.companion.widget.surface

/** 1x1 "Scan" widget: one tap opens the camera. Yellow while a photo waits to be sorted. */
class ScanWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { Button() } }
    }

    @Composable
    private fun Button() {
        currentState(STAMP)
        val ctx = LocalContext.current
        val waiting = pendingScan(ctx).pages().isNotEmpty()
        Box(GlanceModifier.fillMaxSize().clickable(actionStartActivity(ScanActivity.intent(ctx))), contentAlignment = Alignment.Center) {
            Box(GlanceModifier.size(56.dp).surface(R.drawable.bg_widget_round, Glass.tile), contentAlignment = Alignment.Center) {
                WidgetIcon(LineIcons.Scan, 26.dp, if (waiting) Glass.warn else Glass.accent, L(if (waiting) R.string.w_scan_waiting else R.string.w_scan))
            }
        }
    }
}

class ScanReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ScanWidget()
}

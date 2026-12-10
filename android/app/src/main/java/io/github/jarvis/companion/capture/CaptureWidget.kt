package io.github.jarvis.companion.capture

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.provideContent
import androidx.glance.action.clickable
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.fillMaxSize
import androidx.glance.text.Text
import androidx.glance.text.TextAlign
import androidx.glance.text.TextStyle
import androidx.glance.text.FontWeight
import androidx.compose.ui.unit.sp
import androidx.glance.ImageProvider
import androidx.glance.background
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.Jarvis
import androidx.glance.unit.ColorProvider

/** 1x1 "+" widget: one tap opens the quick-capture sheet. */
class CaptureWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { GlanceTheme { Plus(context) } }
    }

    @Composable
    private fun Plus(ctx: Context) {
        Box(
            GlanceModifier.fillMaxSize()
                .background(ImageProvider(R.drawable.bg_glass_pill))
                .clickable(actionStartActivity(CaptureActivity.intent(ctx))),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                "+",
                style = TextStyle(color = ColorProvider(Jarvis.Accent), fontSize = 30.sp, fontWeight = FontWeight.Medium, textAlign = TextAlign.Center),
            )
        }
    }
}

class CaptureReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = CaptureWidget()
}

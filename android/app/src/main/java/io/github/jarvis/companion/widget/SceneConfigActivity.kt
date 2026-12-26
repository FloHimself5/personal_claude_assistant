package io.github.jarvis.companion.widget

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.appwidget.AppWidgetManager
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.lifecycle.lifecycleScope
import io.github.jarvis.companion.data.parseHome
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.ui.Jarvis
import kotlinx.coroutines.launch
import org.json.JSONObject
import io.github.jarvis.companion.ui.kit.Button
import io.github.jarvis.companion.ui.kit.Checkbox

/** Configuration screen of the Home scenes widget: pick up to four scenes (default: the first three). */
class SceneConfigActivity : ComponentActivity() {
    private var widgetId = AppWidgetManager.INVALID_APPWIDGET_ID
    private var scenes by mutableStateOf<List<SceneRef>?>(null)
    private var selected by mutableStateOf<List<String>>(emptyList())
    private var error by mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        widgetId = intent?.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID)
            ?: AppWidgetManager.INVALID_APPWIDGET_ID
        setResult(RESULT_CANCELED, Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId))
        if (widgetId == AppWidgetManager.INVALID_APPWIDGET_ID) return finish()
        setContent { CompanionTheme { Screen() } }
        load()
    }

    private fun load() {
        val store = WidgetStore.get(this)
        lifecycleScope.launch {
            val raw = store.feed(WidgetStore.FEED_HOME) ?: runCatching { Uploader.api(this@SceneConfigActivity)?.rawHome() }
                .onFailure { error = it.message ?: getString(R.string.w_no_server) }.getOrNull()?.also { store.saveFeed(WidgetStore.FEED_HOME, it) }
            val all = raw?.let { runCatching { WidgetLogic.scenes(parseHome(JSONObject(it))) }.getOrNull() }
            if (all == null) {
                error = error ?: getString(R.string.w_home_na)
                return@launch
            }
            selected = WidgetLogic.selectScenes(all, store.scenesFor(widgetId)).map { it.id }
            scenes = all
        }
    }

    private fun save() {
        WidgetStore.get(this).saveScenes(widgetId, selected)
        lifecycleScope.launch {
            runCatching {
                val id = GlanceAppWidgetManager(this@SceneConfigActivity).getGlanceIdBy(widgetId)
                ScenesWidget().update(this@SceneConfigActivity, id)
            }
            setResult(RESULT_OK, Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId))
            finish()
        }
    }

    @androidx.compose.runtime.Composable
    private fun Screen() {
        Column(Modifier.fillMaxSize().padding(16.dp)) {
            Text(stringResource(R.string.w_home_scenes), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
            Text(stringResource(R.string.w_pick_scenes, WidgetLogic.MAX_SCENES), color = Jarvis.TextMuted)
            val list = scenes
            when {
                error != null -> Text(error.orEmpty(), color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = 16.dp))
                list == null -> Text(stringResource(R.string.ui_loading), color = Jarvis.TextMuted, modifier = Modifier.padding(top = 16.dp))
                else -> LazyColumn(Modifier.weight(1f).padding(top = 8.dp)) {
                    items(list, key = { it.id }) { s ->
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(s.id in selected, { selected = WidgetLogic.toggle(selected, s.id) })
                            Column {
                                Text(s.name, color = Jarvis.Text)
                                if (s.room.isNotEmpty()) Text(s.room, color = Jarvis.TextMuted, style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
            }
            Button(onClick = ::save, enabled = scenes != null || error != null, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.ui_save)) }
        }
    }
}

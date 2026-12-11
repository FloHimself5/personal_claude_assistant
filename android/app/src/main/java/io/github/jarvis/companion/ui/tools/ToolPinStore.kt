package io.github.jarvis.companion.ui.tools

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/** Per-device pinned tool ids (SharedPreferences) as observable Compose state. `null` = never changed, use the defaults. */
class ToolPinStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("tool_pins", Context.MODE_PRIVATE)
    var stored: List<String>? by mutableStateOf(ToolPins.decode(prefs.getString(KEY, null)))
        private set

    /** False on a user instance: admin tools are neither listed nor pinned. Set by the host from `/status.role`. */
    var admin: Boolean = true

    /** The list to edit: the stored one, else the defaults for [features]. */
    private fun base(features: Map<String, Boolean>) = stored ?: ToolPins.defaults(features)

    private fun save(ids: List<String>) {
        stored = ids
        prefs.edit().putString(KEY, ToolPins.encode(ids)).apply()
    }

    fun pinned(features: Map<String, Boolean>) = ToolPins.resolve(stored, features, admin)

    fun toggle(id: String, features: Map<String, Boolean>) {
        val cur = base(features)
        save(if (ToolPins.isPinned(stored, features, id, admin)) ToolPins.unpin(cur, id) else ToolPins.pin(cur, id))
    }

    fun move(id: String, delta: Int, features: Map<String, Boolean>) = save(ToolPins.move(base(features), id, delta))

    private companion object {
        const val KEY = "ids"
    }
}

package io.github.jarvis.companion.ui.tools

import android.content.Context
import android.content.Intent
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.graphics.drawable.IconCompat
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R

/** Launcher (long-press the app icon) shortcuts built from the pinned tools, next to the static ones in `shortcuts.xml`. */
object LauncherPins {
    const val MAX = 4
    private const val PREFIX = "tool:"
    private const val ID_PREFIX = "pin_"

    /** The `goTo` name a launcher shortcut sends for [toolId]; [toolIdOf] reads it back. */
    fun goTo(toolId: String) = PREFIX + toolId

    fun toolIdOf(goTo: String?): String? = goTo?.takeIf { it.startsWith(PREFIX) }?.removePrefix(PREFIX)?.takeIf { it.isNotBlank() }

    /** The first [MAX] pinned tools that exist in the registry. */
    fun pick(pinned: List<Tool>): List<Tool> = pinned.filter { ToolRegistry.find(it.id) != null }.take(MAX)

    /** Replaces the dynamic shortcuts with [pinned]; empty clears them. Never throws (launchers differ). */
    fun publish(ctx: Context, pinned: List<Tool>) {
        runCatching {
            val shortcuts = pick(pinned).map { t ->
                val label = t.localName(ctx)
                ShortcutInfoCompat.Builder(ctx, ID_PREFIX + t.id)
                    .setShortLabel(label)
                    .setLongLabel(ctx.getString(R.string.shortcut_tool_long, label))
                    .setIcon(IconCompat.createWithResource(ctx, R.drawable.ic_shortcut_chat))
                    .setIntent(
                        Intent(ctx, MainActivity::class.java)
                            .setAction(MainActivity.ACTION_GOTO)
                            .putExtra(MainActivity.EXTRA_TAB, goTo(t.id)),
                    )
                    .build()
            }
            ShortcutManagerCompat.setDynamicShortcuts(ctx, shortcuts)
        }
    }
}

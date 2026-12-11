package io.github.jarvis.companion.ui.tools

/*
 * The separate Tools screen is gone: tools live in the spaces of the Apps tab (see `ui/Spaces.kt`, `ui/AppsScreen.kt`).
 * What stays here is the localized text of a tool, used by tiles, search and launcher pins.
 */

/** Localized texts of a tool: string resources `tool_<id>_name` / `_desc`, falling back to the registry's English. */
private fun Tool.text(ctx: android.content.Context, suffix: String, fallback: String): String {
    val res = ctx.resources.getIdentifier("tool_${id}_$suffix", "string", ctx.packageName)
    return if (res != 0) ctx.getString(res) else fallback
}

fun Tool.localName(ctx: android.content.Context) = text(ctx, "name", name)

fun Tool.localDescription(ctx: android.content.Context) = text(ctx, "desc", description)

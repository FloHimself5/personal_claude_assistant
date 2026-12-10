package io.github.jarvis.companion.widget

import io.github.jarvis.companion.data.HomeState
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.ShopEntry
import io.github.jarvis.companion.data.TodayItem
import io.github.jarvis.companion.data.hhmm

/** One shopping row as the widget shows it. */
data class ShopLine(val id: Int, val name: String, val qty: String, val by: String?)

/** One scene button: [room] is only used to tell equal scene names apart in the picker. */
data class SceneRef(val id: String, val name: String, val room: String)

/** Pure widget logic (unit-tested): shopping rows, Today rows, scene selection. */
object WidgetLogic {
    const val MAX_SCENES = 4
    const val DEFAULT_SCENES = 3

    fun shopLines(items: List<ShopEntry>, me: String, max: Int): List<ShopLine> =
        items.take(max).map { ShopLine(it.id, it.text, KitchenFormat.qty(it.qty, it.unit), KitchenFormat.byOther(it.addedByInstance, me)) }

    /** "+3 more" when the widget is too small for the whole list, else null. */
    fun more(total: Int, shown: Int): String? = (total - shown).takeIf { it > 0 }?.let { "+$it more" }

    /** Next [max] rows of the day: untimed rows first as the server sorts them, finished rows skipped. */
    fun todayRows(items: List<TodayItem>, max: Int = 3): List<TodayItem> = items.filter { !it.done }.take(max)

    /** "Leave for Dentist" rows carry the transit/delay text in `detail`; other rows show it too, trimmed. */
    fun todayDetail(i: TodayItem): String = i.detail.trim()

    fun todayTime(i: TodayItem): String = i.time?.let(::hhmm) ?: i.clock.lowercase().replaceFirstChar { it.uppercase() }

    /** Whether a Today row warns (delay or cancellation in the detail line). */
    fun todayAlert(i: TodayItem): Boolean =
        Regex("""\+\d+ min|cancel""", RegexOption.IGNORE_CASE).containsMatchIn(i.detail)

    /** Every scene of every room, in server order. */
    fun scenes(h: HomeState): List<SceneRef> =
        h.groups.flatMap { g -> g.scenes.map { SceneRef(it.id, it.name, g.name) } }

    /**
     * The scenes a widget shows: the saved choice (order kept, vanished scenes dropped, at most [MAX_SCENES]); with
     * nothing saved the first [DEFAULT_SCENES]. A saved but now empty choice stays empty ("All off" only).
     */
    fun selectScenes(available: List<SceneRef>, saved: List<String>?): List<SceneRef> {
        if (saved == null) return available.take(DEFAULT_SCENES)
        val byId = available.associateBy { it.id }
        return saved.mapNotNull(byId::get).take(MAX_SCENES)
    }

    /** How many scene buttons fit: the narrow 2x1 widget has room for one next to "All off". */
    fun sceneSlots(widthDp: Int): Int = if (widthDp < 180) 1 else MAX_SCENES

    fun encodeScenes(ids: List<String>): String = ids.joinToString(",")

    fun decodeScenes(raw: String?): List<String>? = raw?.split(",")?.filter { it.isNotBlank() }

    /** Toggles [id] in the picker; a fifth pick is ignored. */
    fun toggle(selected: List<String>, id: String): List<String> = when {
        id in selected -> selected - id
        selected.size >= MAX_SCENES -> selected
        else -> selected + id
    }

    /** Rows that fit in a widget of [heightDp] (header 32 dp, row 36 dp), at least one. */
    fun rowsFor(heightDp: Int, header: Int = 40, row: Int = 36): Int = ((heightDp - header) / row).coerceAtLeast(1)
}

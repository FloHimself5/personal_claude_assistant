package io.github.jarvis.companion.ui.front

import android.content.Context
import android.content.SharedPreferences
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.Sections

/** NEW: the front page with tiles and the orb at the side. CLASSIC: the bottom bar and the chat as start screen. */
enum class StartScreen(val id: String) {
    NEW("new"), CLASSIC("classic");

    companion object {
        val DEFAULT = CLASSIC

        /** The stored choice; [DEFAULT] when nothing (or something unknown) is stored. */
        fun from(id: String?): StartScreen = entries.firstOrNull { it.id == id } ?: DEFAULT
    }
}

/** Pure rules for the choice and order of the tiles (unit tested). */
object TileChoice {
    val DEFAULT = listOf(
        Sections.TODAY, MorePage.KITCHEN, Sections.POST, Sections.HOME, Sections.TRAINING, Sections.MONEY, MorePage.LISTS,
    )

    /** Sections that can be a tile: everything but the conversation, which has its own place at the bottom. */
    fun candidates(avail: (String) -> Boolean): List<String> = Sections.ALL.map { it.id }.filter { it != Sections.JARVIS && avail(it) }

    /** The tiles to show: the user's choice (or the default) without what is off or not allowed here. */
    fun shown(stored: List<String>?, avail: (String) -> Boolean): List<String> =
        (stored ?: DEFAULT).distinct().filter(avail).take(FrontLayout.MAX_TILES)

    /** The sections "More" lists: the ones without a tile. */
    fun rest(shown: List<String>, avail: (String) -> Boolean): List<String> = candidates(avail) - shown.toSet()

    /** [id] takes the place of [target]; the ones between move up. */
    fun move(list: List<String>, id: String, target: String): List<String> {
        val from = list.indexOf(id)
        val to = list.indexOf(target)
        if (from < 0 || to < 0 || from == to) return list
        return list.toMutableList().apply { add(to, removeAt(from)) }
    }

    fun moveBy(list: List<String>, id: String, delta: Int): List<String> =
        list.getOrNull(list.indexOf(id) + delta)?.takeIf { id in list }?.let { move(list, id, it) } ?: list

    /** Puts [with] where [id] was; when [with] is already a tile the two change places. */
    fun replace(list: List<String>, id: String, with: String): List<String> =
        list.map { if (it == id) with else if (it == with) id else it }

    fun remove(list: List<String>, id: String): List<String> = list - id

    fun add(list: List<String>, id: String): List<String> = if (id in list || list.size >= FrontLayout.MAX_TILES) list else list + id

    /**
     * What to store after [shown] was edited into [edited]: tiles hidden right now (a feature that is off for the moment)
     * keep their place behind the visible ones, so they come back when the feature does.
     */
    fun merge(stored: List<String>?, shown: List<String>, edited: List<String>): List<String> =
        edited + (stored ?: DEFAULT).filter { it !in shown && it !in edited }

    fun encode(ids: List<String>) = ids.joinToString(",")

    fun decode(raw: String?): List<String>? = raw?.split(",")?.filter { Sections.byId(it) != null }
}

/** The start screen and its tiles, stored on this phone only. */
object FrontStore {
    private const val LAYOUT = "layout"
    private const val TILES = "tiles"
    private var prefs: SharedPreferences? = null

    var screen by mutableStateOf(StartScreen.DEFAULT)
        private set
    var tiles: List<String>? by mutableStateOf(null)
        private set

    @Synchronized
    fun init(context: Context) {
        if (prefs != null) return
        val p = context.applicationContext.getSharedPreferences("front_page", Context.MODE_PRIVATE)
        prefs = p
        screen = StartScreen.from(p.getString(LAYOUT, null))
        tiles = TileChoice.decode(p.getString(TILES, null))
    }

    fun choose(s: StartScreen) {
        screen = s
        prefs?.edit()?.putString(LAYOUT, s.id)?.apply()
    }

    /** Stores [edited], the new version of the tiles [shown] on screen. */
    fun save(shown: List<String>, edited: List<String>) {
        val next = TileChoice.merge(tiles, shown, edited)
        tiles = next
        prefs?.edit()?.putString(TILES, TileChoice.encode(next))?.apply()
    }

    fun resetTiles() {
        tiles = null
        prefs?.edit()?.remove(TILES)?.apply()
    }
}

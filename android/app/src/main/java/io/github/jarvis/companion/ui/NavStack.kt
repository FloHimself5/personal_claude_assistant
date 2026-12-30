package io.github.jarvis.companion.ui

/**
 * The places the user visited, oldest first; the last one is on screen. Every place is listed once, so Back never bounces
 * between two of them. Pure Kotlin (unit tested); [CompanionApp] keeps one instance across configuration changes.
 *
 * Two rules say where Back (key, gesture and the arrow on the page) leads:
 * - a page goes back to the place it was opened from ([from]), whatever was visited in between: a page opened from the
 *   More list always returns to the More list;
 * - a tab, which is not opened from anywhere, goes back to the place visited before it.
 */
data class NavStack(val places: List<NavState>, val from: Map<String, String> = emptyMap()) {
    constructor(start: NavState) : this(listOf(start))

    val here: NavState get() = places.last()

    /** What Back shows next; null when the user has not been anywhere else. */
    val previous: NavState? get() = from[here.place]?.let(::entry) ?: places.getOrNull(places.size - 2)

    /**
     * Opens [next] from the place shown so far (a row, a card, a link, a notification): Back returns to it.
     * The same place again only updates the remembered sub-page.
     */
    fun go(next: NavState): NavStack = when {
        next.place == here.place -> NavStack(places.dropLast(1) + next, from)
        next.place == Sections.FRONT -> home(next)
        next.place == Sections.MORE -> toMore(next)
        else -> without(next.place).append(next, here.place)
    }

    /**
     * Shows a tab (bar or swipe). The More tab may still have a page open: that page then belongs to the More list, even
     * when it was first opened from somewhere else.
     */
    fun tab(next: NavState): NavStack {
        if (next.place == here.place) return go(next)
        if (next.tab != Sections.MORE || next.page == null) return if (next.place == Sections.MORE) toMore(next) else without(next.place).append(next, null)
        val parents = from.toMutableMap()
        val seen = mutableSetOf(next.place)
        var p = next.place
        while (true) { // up to the first page of this chain
            val up = parents[p] ?: break
            if (up == Sections.MORE || entry(up).tab != Sections.MORE || !seen.add(up)) break
            p = up
        }
        parents[p] = Sections.MORE
        return NavStack(places.filterNot { it.place == next.place } + next, parents).cut()
    }

    /** Leaves the current place for its parent [next] (a breadcrumb, the active tab tapped again): Back does not return into it. */
    fun up(next: NavState): NavStack = if (places.size > 1) without(here.place).tab(next) else NavStack(next)

    /** Leaves for the start screen on purpose: nothing is left to go back to. */
    fun home(start: NavState): NavStack = NavStack(start)

    fun canGoBack(start: NavState): Boolean = places.size > 1 || here.place != start.place

    /** The place Back leads to; with nothing left the [start] screen, and null on the start screen itself (the app closes). */
    fun back(start: NavState): NavStack? {
        val target = previous
        return when {
            target != null -> {
                val rest = without(here.place)
                NavStack(rest.places.filterNot { it.place == target.place } + target, rest.from)
            }
            here.place != start.place -> NavStack(start)
            else -> null
        }
    }

    /** After the bar or the layout changed: a place whose tab is gone is a page of More, one that got a tab is that tab. */
    fun fit(tabs: List<String>): NavStack {
        val old = if (Sections.FRONT in tabs && places.none { it.place == Sections.FRONT }) chain() else this
        val fitted = old.places.map { p ->
            when {
                p.tab == Sections.MORE && p.page != null && p.page in tabs -> NavState(p.page, null)
                p.tab in tabs -> p
                p.tab == Sections.FRONT -> NavState(tabs.first(), null) // back to the classic layout
                else -> NavState(Sections.MORE, p.tab)
            }
        }
        val parents = if (Sections.FRONT in tabs) old.from
        else old.from.filterKeys { it != Sections.FRONT }.mapValues { if (it.value == Sections.FRONT) tabs.first() else it.value }.filter { it.key != it.value }
        return NavStack(fitted.asReversed().distinctBy { it.place }.asReversed(), parents)
    }

    /** One line per place: tab, page, opened from. */
    fun encode(): List<String> = places.map { listOf(it.tab, it.page.orEmpty(), from[it.place].orEmpty()).joinToString(SEP) }

    /** The place [id] as it was left, or as it would be opened. */
    private fun entry(id: String): NavState = places.lastOrNull { it.place == id }
        ?: if (id == Sections.MORE || id == Sections.FRONT) NavState(id, null) else NavState(Sections.MORE, id)

    /** The More list: whatever was opened from it is closed, so it never leads back into one of its own pages. */
    private fun toMore(next: NavState): NavStack {
        val under = places.map { it.place }.filter { it == Sections.MORE || comesFromMore(it) }.toSet()
        val rest = places.filterNot { it.place in under }
        val opener = if (here.place in under) from[Sections.MORE] else here.place.takeIf { here.tab == Sections.MORE }
        return NavStack(rest + next, (from - under).filterValues { it !in under } + listOfNotNull(opener?.let { Sections.MORE to it })).cut()
    }

    private fun comesFromMore(id: String): Boolean {
        val seen = mutableSetOf(id)
        var p = from[id]
        while (p != null && seen.add(p)) {
            if (p == Sections.MORE) return true
            p = from[p]
        }
        return false
    }

    /** Forgets [id]; pages opened from it go back to where it came from (from a tab: to the place visited before). */
    private fun without(id: String): NavStack {
        val up = from[id]?.takeIf { entry(id).tab == Sections.MORE }
        val parents = (from - id).mapNotNull { (k, v) -> if (v != id) k to v else if (up != null && up != k) k to up else null }.toMap()
        return NavStack(places.filterNot { it.place == id }, parents)
    }

    private fun append(next: NavState, opener: String?): NavStack =
        NavStack(places + next, if (opener == null) from - next.place else from + (next.place to opener)).cut()

    /** Only the way that led to the place on screen. */
    private fun chain(): NavStack {
        val ids = mutableListOf(here.place)
        while (true) ids += from[ids.last()]?.takeIf { it !in ids } ?: break
        return NavStack(ids.asReversed().map(::entry).filter { it.tab == Sections.MORE }.ifEmpty { listOf(here) }, from.filterKeys { it in ids }.filterValues { entry(it).tab == Sections.MORE })
    }

    private fun cut(): NavStack {
        val kept = places.takeLast(MAX)
        val ids = kept.map { it.place }.toSet()
        return NavStack(kept, from.filterKeys { it in ids })
    }

    companion object {
        const val MAX = 20
        private const val SEP = "|"

        fun decode(raw: List<String>): NavStack? {
            val rows = raw.map { it.split(SEP) }
            val places = rows.map { NavState(it[0], it.getOrNull(1)?.ifEmpty { null }) }
            if (places.isEmpty()) return null
            val from = rows.mapIndexedNotNull { i, r -> r.getOrNull(2)?.ifEmpty { null }?.let { places[i].place to it } }.toMap()
            return NavStack(places, from)
        }
    }
}

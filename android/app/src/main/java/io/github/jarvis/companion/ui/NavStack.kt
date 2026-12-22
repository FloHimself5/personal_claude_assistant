package io.github.jarvis.companion.ui

/**
 * The places the user visited, oldest first; the last one is on screen. Back returns to the place before, whatever
 * brought the user here (a tap, a swipe, a link, a notification). Every place is listed once, so Back never bounces
 * between two of them. Pure Kotlin (unit tested); [CompanionApp] keeps one instance across configuration changes.
 */
data class NavStack(val places: List<NavState>) {
    constructor(start: NavState) : this(listOf(start))

    val here: NavState get() = places.last()

    /** What Back shows next; null when the user has not been anywhere else. */
    val previous: NavState? get() = places.getOrNull(places.size - 2)

    /** Shows [next]; the place shown so far stays behind it. The same place again only updates the remembered sub-page. */
    fun go(next: NavState): NavStack =
        NavStack((places.filterNot { it.place == next.place } + next).takeLast(MAX))

    /** Leaves the current place for its parent [next] (a breadcrumb, the active tab tapped again): Back does not return into it. */
    fun up(next: NavState): NavStack = (if (places.size > 1) NavStack(places.dropLast(1)) else NavStack(next)).go(next)

    /** Leaves for the start screen on purpose: nothing is left to go back to. */
    fun home(start: NavState): NavStack = NavStack(start)

    fun canGoBack(start: NavState): Boolean = places.size > 1 || here.place != start.place

    /** The place before; with nothing left the [start] screen, and null on the start screen itself (the app closes). */
    fun back(start: NavState): NavStack? = when {
        places.size > 1 -> NavStack(places.dropLast(1))
        here.place != start.place -> NavStack(start)
        else -> null
    }

    /** After the bar or the layout changed: a place whose tab is gone is a page of More, one that got a tab is that tab. */
    fun fit(tabs: List<String>): NavStack {
        val fitted = places.map { p ->
            when {
                p.tab == Sections.MORE && p.page != null && p.page in tabs -> NavState(p.page, null)
                p.tab in tabs -> p
                p.tab == Sections.FRONT -> NavState(tabs.first(), null) // back to the classic layout
                else -> NavState(Sections.MORE, p.tab)
            }
        }
        return NavStack(fitted.asReversed().distinctBy { it.place }.asReversed())
    }

    fun encode(): List<String> = places.map { it.tab + SEP + it.page.orEmpty() }

    companion object {
        const val MAX = 20
        private const val SEP = "|"

        fun decode(raw: List<String>): NavStack? = raw.map { s ->
            NavState(s.substringBefore(SEP), s.substringAfter(SEP, "").ifEmpty { null })
        }.takeIf { it.isNotEmpty() }?.let(::NavStack)
    }
}

package io.github.jarvis.companion.data

import io.github.jarvis.companion.R

/**
 * One contextual chip above the chat input. A tap runs the tool [toolId] (when set), else sends [command] or the
 * localized prompt [promptRes].
 */
data class Suggestion(val id: String, val labelRes: Int, val toolId: String? = null, val command: String = "", val promptRes: Int = 0)

/** What the rules look at; all of it is already on the phone (clock, zones the phone is inside, live leave-by, server features). */
data class SuggestionInput(
    val hour: Int,
    val insideZones: Set<String> = emptySet(),
    /** Next departure inside the leave-by window (epoch ms), see [NowStrip.leaveAt]. */
    val leaveAt: Long? = null,
    val features: Map<String, Boolean> = emptyMap(),
)

/**
 * Simple local rules for the chips above the input bar: at most [MAX], and none when nothing is relevant.
 * Order: near leave-by → route, supermarket zone → shopping list, morning → briefing + commute, evening → tomorrow.
 */
object Suggestions {
    const val MAX = 3
    val MORNING = 5..10
    val EVENING = 18..22

    /** Zone-name fragments that mean "I am shopping" (zone names are the user's own, so match loosely). */
    private val SHOP_WORDS = listOf("supermarkt", "supermarket", "grocery", "market", "shop", "store", "rewe", "lidl", "aldi", "edeka", "kaufland")

    fun isShopZone(name: String) = SHOP_WORDS.any { name.contains(it, ignoreCase = true) }

    fun select(i: SuggestionInput): List<Suggestion> = buildList {
        if (i.leaveAt != null) add(Suggestion("route", R.string.sg_route, promptRes = R.string.jt_qa_leave_prompt))
        if (i.features["kitchen"] == true && i.insideZones.any(::isShopZone)) add(Suggestion("shopping", R.string.sg_shopping, toolId = "shopping"))
        if (i.hour in MORNING) {
            if (i.features["briefing"] != false) add(Suggestion("briefing", R.string.sg_briefing, command = "/routine run briefing"))
            if (i.features["commute"] == true && i.leaveAt == null) add(Suggestion("commute", R.string.sg_commute, toolId = "commute"))
        }
        if (i.hour in EVENING) add(Suggestion("tomorrow", R.string.sg_tomorrow, promptRes = R.string.sg_tomorrow_prompt))
    }.take(MAX)
}

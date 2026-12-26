package io.github.jarvis.companion.ui.tools

import androidx.compose.ui.graphics.vector.ImageVector
import io.github.jarvis.companion.ui.Launch
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.ToolSheet
import io.github.jarvis.companion.ui.kit.LineIcons

enum class ToolGroup(val title: String) {
    DAILY("Daily"),
    HOME_KITCHEN("Home & kitchen"),
    ON_THE_MOVE("On the move"),
    JARVIS("Jarvis & agents"),
}

/** What a tool does when opened. The host (CompanionApp) maps these onto navigation. */
sealed interface ToolAction {
    /** A More sub-page; [kitchenTab] picks the Kitchen tab (0 shopping, 1 stock, 2 recipes), [kitchenView] "cookable" or "scan". */
    data class Page(val page: String, val kitchenTab: Int = 0, val kitchenView: String? = null) : ToolAction
    data class Dashboard(val path: String) : ToolAction
    data class GoTab(val tab: String) : ToolAction
    data class Send(@androidx.annotation.StringRes val textRes: Int) : ToolAction
    data class Prefill(@androidx.annotation.StringRes val textRes: Int) : ToolAction
    data class Start(val launch: Launch) : ToolAction
    /** The vault screen (its own secure activity). */
    data object Vault : ToolAction
    /** The big-button Drive screen (also reachable without the car). */
    data object Drive : ToolAction
    /** A native sheet (todos, commute, messages, briefing) instead of a chat message. */
    data class Sheet(val sheet: io.github.jarvis.companion.ui.ToolSheet) : ToolAction
    /** All lights off, with an Undo toast. */
    data object LightsOff : ToolAction
}

/**
 * One tool of the app. [feature] is a `/status` feature flag the tool needs (null = always there);
 * with [hiddenUnlessKnown] the tool does not even show as "not available" while the server has no such flag.
 */
data class Tool(
    val id: String,
    val name: String,
    val icon: ImageVector,
    val group: ToolGroup,
    val description: String,
    val action: ToolAction,
    val feature: String? = null,
    val hiddenUnlessKnown: Boolean = false,
    /** Only the admin instance's owner sees it (dashboard errors/jobs/usage, agents admin). */
    val adminOnly: Boolean = false,
)

/** The single list of tools: adding a feature to the app = one entry here. */
object ToolRegistry {
    val ALL: List<Tool> = listOf(
        Tool("today", "Today", LineIcons.Today, ToolGroup.DAILY, "Agenda, weather, what is next", ToolAction.GoTab("today"), "today"),
        Tool("ask_today", "What's on today?", LineIcons.Chat, ToolGroup.DAILY, "Open My day: agenda, weather, what is next", ToolAction.GoTab("today")),
        Tool("todos", "Todos", LineIcons.Todo, ToolGroup.DAILY, "Your open todos", ToolAction.Sheet(ToolSheet.TODOS), "todos"),
        Tool("messages", "Messages", LineIcons.Mail, ToolGroup.DAILY, "Write to the other Jarvis", ToolAction.Sheet(ToolSheet.MESSAGES), "messages"),
        Tool("library", "Files", LineIcons.Folder, ToolGroup.DAILY, "Library and reports from Jarvis", ToolAction.Page(MorePage.FILES), "files"),
        Tool("contracts", "Contracts", LineIcons.Contract, ToolGroup.DAILY, "Subscriptions, contracts and their notice periods", ToolAction.Page("money/contracts"), "contracts"),
        Tool("vault", "Vault", LineIcons.Lock, ToolGroup.DAILY, "Encrypted files only you can open", ToolAction.Vault, "vault", hiddenUnlessKnown = true),
        Tool("health", "Health", LineIcons.Pulse, ToolGroup.DAILY, "Health Connect sync and trends", ToolAction.Page(MorePage.HEALTH), "health"),
        Tool("voice_memo", "Voice memo", LineIcons.Mic, ToolGroup.DAILY, "Record a memo for Jarvis", ToolAction.Start(Launch.MEMO), "upload"),
        Tool("photo", "Photo / document", LineIcons.Camera, ToolGroup.DAILY, "Upload a photo or document", ToolAction.Start(Launch.PHOTO), "upload"),
        Tool("paperwork", "Scan letter", LineIcons.Scan, ToolGroup.DAILY, "File a letter, get its deadlines reminded", ToolAction.Page(MorePage.PAPERWORK), "paperwork"),
        Tool("learn", "Learn", LineIcons.Learn, ToolGroup.DAILY, "Daily French: cards, stories, progress", ToolAction.Page(MorePage.LEARN), "learning", hiddenUnlessKnown = true),

        Tool("shopping", "Shopping", LineIcons.Shopping, ToolGroup.HOME_KITCHEN, "The shopping list", ToolAction.Page(MorePage.KITCHEN, 0), "kitchen"),
        Tool("stock", "Stock", LineIcons.Jar, ToolGroup.HOME_KITCHEN, "What is in the pantry", ToolAction.Page(MorePage.KITCHEN, 1), "kitchen"),
        Tool("recipes", "Recipes", LineIcons.Pan, ToolGroup.HOME_KITCHEN, "Recipes and what is missing", ToolAction.Page(MorePage.KITCHEN, 2), "kitchen"),
        Tool("scan", "Scan purchases", LineIcons.Barcode, ToolGroup.HOME_KITCHEN, "Add groceries by scanning", ToolAction.Page(MorePage.KITCHEN, 1, "scan"), "kitchen"),
        Tool("cook", "What can I cook?", LineIcons.Pot, ToolGroup.HOME_KITCHEN, "Recipes that fit your stock", ToolAction.Page(MorePage.KITCHEN, 2, "cookable"), "kitchen"),
        Tool("home", "Home", LineIcons.Light, ToolGroup.HOME_KITCHEN, "Rooms, lights and scenes", ToolAction.GoTab("home"), "home"),
        Tool("lights_off", "Lights off", LineIcons.Moon, ToolGroup.HOME_KITCHEN, "Switch all lights off", ToolAction.LightsOff, "home"),

        Tool("commute", "Route to work", LineIcons.Train, ToolGroup.ON_THE_MOVE, "Best way to work right now", ToolAction.Sheet(ToolSheet.COMMUTE), "commute"),
        Tool("car", "Car & parking", LineIcons.Car, ToolGroup.ON_THE_MOVE, "Bluetooth car, parking spot", ToolAction.Page(MorePage.CAR), "parking"),
        Tool("drive", "Drive mode", LineIcons.Wheel, ToolGroup.ON_THE_MOVE, "Big buttons for the car", ToolAction.Drive),
        Tool("location", "Location", LineIcons.Location, ToolGroup.ON_THE_MOVE, "Tracking, zones, pause", ToolAction.Page(MorePage.LOCATION), "location"),

        Tool("agents", "Agents & jobs", LineIcons.Agents, ToolGroup.JARVIS, "Running sub-agents and their jobs", ToolAction.GoTab("jarvis"), "jobs", adminOnly = true),
        Tool("dashboard", "Dashboard", LineIcons.Chart, ToolGroup.JARVIS, "Usage, jobs, errors, panels", ToolAction.Dashboard("/"), "dashboard", adminOnly = true),
        // pairing, VPN and version live in the "Jarvis server" card at the top of Connections
        Tool("status", "Status", LineIcons.Signal, ToolGroup.JARVIS, "Server, connection, version, VPN", ToolAction.Page(MorePage.CONNECTIONS)),
    )

    private val byId = ALL.associateBy { it.id }

    fun find(id: String): Tool? = byId[id]

    /** Is [tool] usable on a server with these `/status` [features]? */
    fun available(tool: Tool, features: Map<String, Boolean>, admin: Boolean = true): Boolean =
        (admin || !tool.adminOnly) && (tool.feature == null || features[tool.feature] == true)

    /** Tools shown on the Tools page: available ones, and (collapsed) the unavailable ones, minus those hidden until known. */
    fun visible(features: Map<String, Boolean>, admin: Boolean = true): List<Tool> =
        ALL.filter { available(it, features, admin) }

    /** Tools this server does not offer (collapsed on the Tools page); admin tools are not listed for a user at all. */
    fun unavailable(features: Map<String, Boolean>, admin: Boolean = true): List<Tool> =
        ALL.filter { (admin || !it.adminOnly) && !available(it, features, admin) && !(it.hiddenUnlessKnown && it.feature !in features) }
}

/** Pin list logic (pure): the stored list is `null` until the user changes it, then the defaults no longer apply. */
object ToolPins {
    const val MAX = 8
    val DEFAULT_IDS = listOf("shopping", "home", "commute", "messages")

    fun defaults(features: Map<String, Boolean>): List<String> =
        DEFAULT_IDS.filter { id -> ToolRegistry.find(id)?.let { ToolRegistry.available(it, features) } == true }

    /** The pinned tools to show: stored (or default) ids that exist and are available, at most [MAX]. */
    fun resolve(stored: List<String>?, features: Map<String, Boolean>, admin: Boolean = true): List<Tool> =
        (stored ?: defaults(features)).mapNotNull { ToolRegistry.find(it) }.filter { ToolRegistry.available(it, features, admin) }.take(MAX)

    fun isPinned(stored: List<String>?, features: Map<String, Boolean>, id: String, admin: Boolean = true): Boolean =
        resolve(stored, features, admin).any { it.id == id }

    /** Returns the new stored list, or the same one when pinning is not possible (unknown tool, full). */
    fun pin(current: List<String>, id: String): List<String> =
        if (id in current || current.size >= MAX || ToolRegistry.find(id) == null) current else current + id

    fun unpin(current: List<String>, id: String): List<String> = current - id

    /** Moves [id] by [delta] places (clamped). */
    fun move(current: List<String>, id: String, delta: Int): List<String> {
        val i = current.indexOf(id)
        if (i < 0) return current
        val j = (i + delta).coerceIn(0, current.lastIndex)
        if (i == j) return current
        return current.toMutableList().also { it.add(j, it.removeAt(i)) }
    }

    fun encode(ids: List<String>): String = ids.joinToString(",")

    fun decode(raw: String?): List<String>? = raw?.split(",")?.filter { it.isNotBlank() }
}

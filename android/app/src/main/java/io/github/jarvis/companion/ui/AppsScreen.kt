package io.github.jarvis.companion.ui

import android.widget.Toast
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Roles
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.FilesLogic
import io.github.jarvis.companion.ui.tools.Tool
import io.github.jarvis.companion.ui.tools.ToolPinStore
import io.github.jarvis.companion.ui.tools.ToolPins
import io.github.jarvis.companion.ui.tools.ToolRegistry
import io.github.jarvis.companion.ui.tools.localDescription
import io.github.jarvis.companion.ui.tools.localName

/** Everything the Apps tab needs to open and pin items; built once in [CompanionApp]. */
class AppsHost(
    val open: (String) -> Unit,
    val openTool: (Tool) -> Unit,
    val prefs: MorePrefs,
    val store: SectionStore,
    val avail: (String) -> Boolean,
    val pins: ToolPinStore,
    val features: Map<String, Boolean>,
    val admin: Boolean,
    /** The classic layout has a bottom bar to pin sections to. */
    val bar: Boolean = true,
) {
    /** Opens an [AppItem] key and remembers it as recently used. */
    fun openKey(key: String) {
        if (!AppItem.known(key)) return
        prefs.opened(key)
        val id = AppItem.id(key)
        if (AppItem.isTool(key)) ToolRegistry.find(id)?.let(openTool) else open(id)
    }
}

@Composable
fun spaceTitle(id: String): String = stringResource(
    when (id) {
        Spaces.HOUSEHOLD -> R.string.space_household_title
        Spaces.PAPERS -> R.string.space_papers_title
        Spaces.PEOPLE -> R.string.space_people_title
        Spaces.ME -> R.string.space_me_title
        Spaces.ON_THE_GO -> R.string.space_onthego_title
        else -> R.string.space_jarvis_title
    },
)

@Composable
private fun spaceSub(id: String): String = stringResource(
    when (id) {
        Spaces.HOUSEHOLD -> R.string.space_household_sub
        Spaces.PAPERS -> R.string.space_papers_sub
        Spaces.PEOPLE -> R.string.space_people_sub
        Spaces.ME -> R.string.space_me_sub
        Spaces.ON_THE_GO -> R.string.space_onthego_sub
        else -> R.string.space_jarvis_sub
    },
)

@Composable
private fun areaTitle(sec: Section) = Sections.titleRes(sec.id)?.let { stringResource(it) } ?: sec.title

@Composable
private fun areaDetail(sec: Section) = Sections.detailRes(sec.id)?.let { stringResource(it) } ?: sec.detail

/** Title and tile icon of an [AppItem] key. */
@Composable
private fun ItemLabel(key: String): String {
    val ctx = LocalContext.current
    val id = AppItem.id(key)
    return if (AppItem.isTool(key)) ToolRegistry.find(id)?.localName(ctx) ?: id else Sections.byId(id)?.let { areaTitle(it) } ?: id
}

@Composable
private fun ItemIcon(key: String) {
    val id = AppItem.id(key)
    if (AppItem.isTool(key)) Text(ToolRegistry.find(id)?.icon.orEmpty(), style = MaterialTheme.typography.titleLarge)
    else Sections.byId(id)?.let { SectionIcon(it) }
}

/** Long-press menu around [content]: pin to the bottom bar, pin to the launcher, favourite. */
@Composable
private fun ItemMenuBox(key: String, host: AppsHost, modifier: Modifier = Modifier, content: @Composable (onLongClick: () -> Unit) -> Unit) {
    var show by remember { mutableStateOf(false) }
    val ctx = LocalContext.current
    val actions = ItemMenu.of(key)
    Box(modifier) {
        content { show = true }
        DropdownMenu(show, { show = false }) {
            actions.barSection?.takeIf { host.bar }?.let { sec ->
                val on = sec in host.store.pinned(host.avail)
                val full = stringResource(R.string.cust_full)
                DropdownMenuItem(
                    text = { Text(stringResource(if (on) R.string.apps_unpin_bar else R.string.apps_pin_bar)) },
                    onClick = { show = false; if (!host.store.toggle(sec, host.avail)) Toast.makeText(ctx, full, Toast.LENGTH_SHORT).show() },
                )
            }
            actions.launcherTool?.let { tool ->
                val on = ToolPins.isPinned(host.pins.stored, host.features, tool, host.pins.admin)
                DropdownMenuItem(
                    text = { Text(stringResource(if (on) R.string.apps_unpin_launcher else R.string.apps_pin_launcher)) },
                    onClick = { show = false; host.pins.toggle(tool, host.features) },
                )
            }
            val fav = key in host.prefs.favourites
            DropdownMenuItem(
                text = { Text(stringResource(if (fav) R.string.apps_fav_remove else R.string.apps_fav_add)) },
                onClick = { show = false; host.prefs.toggleFavourite(key) },
            )
        }
    }
}

/** A square-ish tile: icon, title and optional second line / badge. */
@Composable
private fun AppTile(title: String, sub: String?, badge: RowBadge?, modifier: Modifier, onLongClick: (() -> Unit)?, onClick: () -> Unit, icon: @Composable () -> Unit) {
    GlassCard(modifier.fillMaxWidth(), padding = 12.dp, onClick = onClick, onLongClick = onLongClick) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            icon()
            Spacer(Modifier.weight(1f))
            if (badge != null) BadgeChip(badge)
        }
        Text(title, Modifier.padding(top = 6.dp), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text, maxLines = 1)
        if (sub != null) Text(sub, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted, maxLines = 2)
    }
}

/** Tiles laid out in [columns] columns (no lazy grid: this sits inside a scrolling column). */
@Composable
private fun <T> TileGrid(items: List<T>, columns: Int, tile: @Composable (T, Modifier) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        items.chunked(columns).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                row.forEach { tile(it, Modifier.weight(1f)) }
                repeat(columns - row.size) { Spacer(Modifier.weight(1f)) }
            }
        }
    }
}

@Composable
private fun columns(): Int = if (LocalConfiguration.current.screenWidthDp >= 600) 3 else 2

@Composable
private fun ToolTile(tool: Tool, host: AppsHost, modifier: Modifier) {
    val ctx = LocalContext.current
    val key = AppItem.tool(tool.id)
    ItemMenuBox(key, host, modifier) { long ->
        AppTile(tool.localName(ctx), tool.localDescription(ctx), null, Modifier, long, { host.openKey(key) }) {
            Text(tool.icon, style = MaterialTheme.typography.titleLarge)
        }
    }
}

/** A horizontally scrolling row of small chips (favourites, recents). */
@Composable
private fun KeyChips(label: String, keys: List<String>, host: AppsHost) {
    if (keys.isEmpty()) return
    MonoLabel(label.uppercase(), Modifier.padding(start = 20.dp, top = 14.dp, bottom = 4.dp))
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        keys.forEach { key ->
            ItemMenuBox(key, host) { long ->
                GlassCard(Modifier.width(112.dp), padding = 10.dp, onClick = { host.openKey(key) }, onLongClick = long) {
                    ItemIcon(key)
                    Text(ItemLabel(key), Modifier.padding(top = 4.dp), style = MaterialTheme.typography.labelLarge, color = Jarvis.Text, maxLines = 1)
                }
            }
        }
    }
}

/** The one-time card after the rename. */
@Composable
private fun MigrationCard(onDismiss: () -> Unit) {
    Box(Modifier.padding(horizontal = 16.dp, vertical = 6.dp)) {
        GlassCard(Modifier.fillMaxWidth(), padding = 0.dp, border = Jarvis.Border) {
            Row(Modifier.padding(start = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.apps_migration), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text)
                IconButton(onClick = onDismiss) { Icon(Icons.Default.Close, stringResource(R.string.cd_apps_migration_dismiss), tint = Jarvis.TextMuted) }
            }
        }
    }
}

/** The searchable items of Apps: areas and tools of the spaces that are offered here, plus settings pages and Connections cards. */
@Composable
private fun searchEntries(host: AppsHost, spaces: List<SpaceDef>): List<SettingsEntry> {
    val ctx = LocalContext.current
    val items = buildList {
        spaces.forEach { sp ->
            Spaces.areas(sp, host.admin, host.avail).forEach { id ->
                Sections.byId(id)?.let { add(AppsSearch.areaEntry(id, areaTitle(it), areaDetail(it) + " " + spaceTitle(sp.id))) }
            }
            Spaces.tools(sp, host.features, host.admin, host.avail).forEach {
                add(AppsSearch.toolEntry(it.id, it.localName(ctx), it.localDescription(ctx) + " " + it.name + " " + spaceTitle(sp.id)))
            }
        }
    }
    return items + settingsEntries()
}

/** The Apps tab: search, favourites, recently used, the space tiles, Settings, Help. */
@Composable
fun AppsScreen(
    vm: AppViewModel,
    state: UiState,
    host: AppsHost,
    openDashboard: ((String) -> Unit)?,
    badges: Map<String, RowBadge>,
    inboxCount: Int,
    modifier: Modifier = Modifier,
    update: io.github.jarvis.companion.update.UpdateInfo? = null,
) {
    val ctx = LocalContext.current
    val prefs = host.prefs
    val setupDone = rememberSetupDone(state.paired)
    var query by rememberSaveable { mutableStateOf("") }
    val spaces = Spaces.visible(host.features, host.admin, host.avail)
    val entries = searchEntries(host, spaces)
    val goSetting = rememberOpenSetting(vm, host.open)
    val files by vm.files.state.collectAsStateWithLifecycle()
    val filesOn = host.features["files"] == true
    LaunchedEffect(filesOn) { if (filesOn) vm.files.refreshAttention() }
    val spaceBadges = BadgeLogic.spaces(badges, inboxCount, if (filesOn) FilesLogic.deadlineCount(files.attention) else 0)
    val cols = columns()

    val scroll = rememberScrollState()
    ScrollToTopOnRetap(scroll)
    Column(modifier.fillMaxSize().verticalScroll(scroll).padding(bottom = 16.dp)) {
        ScreenTitle(stringResource(R.string.more_title))
        if (!prefs.migrationDismissed) MigrationCard { prefs.migrationDismissed = true }
        StatusHeader(state) { host.open(MorePage.CONNECTIONS) }
        if (SetupLogic.visible(setupDone, prefs.setupDismissed)) {
            SetupCard(setupDone, onDismiss = { prefs.setupDismissed = true }, onStep = { step ->
                when (step) {
                    SetupStep.PAIRED -> host.open(MorePage.CONNECTIONS)
                    SetupStep.NOTIFICATIONS -> host.open(MorePage.NOTIFICATIONS)
                    SetupStep.CALENDAR -> goSetting("conn:calendar")
                    SetupStep.ASSISTANT -> io.github.jarvis.companion.assist.AssistSettings.open(ctx)
                    SetupStep.MUSIC -> goSetting("conn:music")
                }
            })
        }
        OutlinedTextField(
            query, { query = it }, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
            placeholder = { Text(stringResource(R.string.apps_search_hint), color = Jarvis.TextMuted) },
            leadingIcon = { Icon(Icons.Default.Search, null, tint = Jarvis.Accent) },
            singleLine = true, keyboardOptions = KeyboardOptions.Default,
        )
        if (query.isNotBlank()) {
            val hits = AppsSearch.match(query, entries)
            if (hits.isEmpty()) Text(stringResource(R.string.search_none), Modifier.padding(20.dp), color = Jarvis.TextMuted)
            Column(Modifier.padding(horizontal = 16.dp)) {
                hits.forEach { e ->
                    val sub = when {
                        AppItem.isArea(e.id) -> Spaces.ofArea(AppItem.id(e.id))?.let { spaceTitle(it.id) }
                        AppItem.isTool(e.id) -> Spaces.ofTool(AppItem.id(e.id))?.let { spaceTitle(it.id) }
                        else -> stringResource(R.string.page_settings)
                    }
                    Column(
                        Modifier.fillMaxWidth().clickable {
                            if (AppItem.isArea(e.id) || AppItem.isTool(e.id)) host.openKey(e.id) else goSetting(e.id)
                        }.padding(horizontal = 8.dp, vertical = 10.dp),
                    ) {
                        Text(e.title, style = MaterialTheme.typography.bodyLarge, color = Jarvis.Text)
                        if (sub != null) Text(sub, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                    }
                }
            }
            return@Column
        }

        KeyChips(stringResource(R.string.apps_favourites), prefs.favourites, host)
        KeyChips(stringResource(R.string.apps_recent), prefs.recents, host)

        MonoLabel(stringResource(R.string.apps_spaces).uppercase(), Modifier.padding(start = 20.dp, top = 14.dp, bottom = 4.dp))
        Box(Modifier.padding(horizontal = 16.dp)) {
            TileGrid(spaces, cols) { sp, mod ->
                AppTile(spaceTitle(sp.id), spaceSub(sp.id), spaceBadges[sp.id], mod, null, { host.open(Spaces.pageId(sp.id)) }) {
                    Text(sp.icon, style = MaterialTheme.typography.headlineSmall)
                }
            }
        }

        MoreGroup(stringResource(R.string.group_settings)) {
            MoreRow(
                stringResource(R.string.page_settings), stringResource(R.string.apps_settings_sub), BadgeLogic.settings(badges),
                Icons.Default.Settings,
            ) { host.open(MorePage.SETTINGS) }
        }
        MoreGroup(stringResource(R.string.group_help)) {
            val st = state.status
            val role = st?.role
            if (st != null && Roles.canAskAdmin(role, st.adminName)) {
                val sent = stringResource(R.string.help_sent, st.adminName)
                val failed = stringResource(R.string.help_failed)
                var helpOpen by remember { mutableStateOf(false) }
                MoreRow(stringResource(R.string.help_admin, st.adminName), stringResource(R.string.help_admin_sub), null) { helpOpen = true }
                if (helpOpen) {
                    HelpSheet(
                        onSend = { topic, text ->
                            helpOpen = false
                            vm.askAdmin(topic, text) { ok -> Toast.makeText(ctx, if (ok) sent else failed, Toast.LENGTH_LONG).show() }
                        },
                        onClose = { helpOpen = false },
                    )
                }
                if (openDashboard != null) Divide()
            }
            if (openDashboard != null) {
                MoreRow(stringResource(R.string.sec_dashboard_title), stringResource(R.string.more_dashboard_sub), null) { openDashboard("/") }
            }
        }
    }
}

/** A space's page: its areas as rows, its tools as a tile grid below. */
@Composable
fun SpaceHub(space: SpaceDef, host: AppsHost) {
    val areas = Spaces.areas(space, host.admin, host.avail).mapNotNull(Sections::byId)
    val tools = Spaces.tools(space, host.features, host.admin, host.avail)
    if (areas.isEmpty() && tools.isEmpty()) Text(stringResource(R.string.apps_space_empty), color = Jarvis.TextMuted, modifier = Modifier.padding(top = 12.dp))
    if (areas.isNotEmpty()) {
        MonoLabel(stringResource(R.string.group_areas).uppercase(), Modifier.padding(start = 4.dp))
        Column(Modifier.fillMaxWidth().glass()) {
            areas.forEachIndexed { i, sec ->
                if (i > 0) Divide()
                val key = AppItem.area(sec.id)
                ItemMenuBox(key, host) { long ->
                    MoreRow(areaTitle(sec), areaDetail(sec), null, sec.icon, onLongClick = long) { host.openKey(key) }
                }
            }
        }
    }
    if (tools.isNotEmpty()) {
        MonoLabel(stringResource(R.string.tools_title).uppercase(), Modifier.padding(start = 4.dp, top = 8.dp))
        TileGrid(tools, columns()) { t, mod -> ToolTile(t, host, mod) }
    }
}

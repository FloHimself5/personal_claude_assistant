package io.github.jarvis.companion.ui

import android.content.Context
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.background
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.R
import io.github.jarvis.companion.ui.front.FrontPages
import io.github.jarvis.companion.ui.front.FrontStore
import io.github.jarvis.companion.ui.front.StartScreen
import io.github.jarvis.companion.assist.AssistSettings
import io.github.jarvis.companion.connections.Media
import io.github.jarvis.companion.connections.PhoneCalendar
import io.github.jarvis.companion.data.HelpRequest
import io.github.jarvis.companion.data.Roles
import io.github.jarvis.companion.notify.Notifier

/** Sub-pages of the More tab. */
object MorePage {
    /** Retired: the Tools screen is part of Apps now (the id still routes there, see [EntryPoints]). */
    const val TOOLS = "tools"
    /** Files: the native library page (`/library`). */
    const val FILES = "files"
    const val SETTINGS = "settings"
    const val DASHBOARD = "dashboard"
    const val HEALTH = "health"
    const val KITCHEN = "kitchen"
    const val LOCATION = "location"
    const val NOTIFICATIONS = "notifications"
    const val CAR = "car"
    /** Retired page id: pairing now lives in the Connections screen's server card (still routed there). */
    const val CONNECTION = "connection"
    const val LEARN = "learn"
    const val NOTES = "notes"
    const val LISTS = "lists"
    const val US = "us"
    const val UPDATE = "update"
    const val CONNECTIONS = "connections"
    const val LANGUAGE = "language"
    const val APPEARANCE = "appearance"
    const val MAP_STYLE = "map_style"
    const val ASSISTANT = "assistant"
    const val SERVER = "server"
    const val PAPERWORK = "paperwork"
    const val DID = "did"
    const val INTERESTS = "interests"

    @Composable
    fun title(page: String): String = when (page) {
        SETTINGS -> stringResource(R.string.page_settings)
        NOTIFICATIONS -> stringResource(R.string.page_notifications)
        UPDATE -> stringResource(R.string.page_update)
        CONNECTIONS, CONNECTION -> stringResource(R.string.page_connections)
        Sections.CUSTOMIZE -> stringResource(R.string.page_customize)
        LANGUAGE -> stringResource(R.string.page_language)
        APPEARANCE -> stringResource(R.string.page_appearance)
        MAP_STYLE -> stringResource(R.string.page_map_style)
        FrontPages.SETTINGS -> stringResource(R.string.front_page_title)
        FrontPages.ALL_APPS -> stringResource(R.string.front_all_apps)
        else -> Spaces.ofPage(page)?.let { spaceTitle(it.id) } ?: Sections.titleRes(page)?.let { stringResource(it) } ?: page
    }
}

/** Where a settings-search hit or setup step leads. */
private const val CONN_PREFIX = "conn:"

/** Which setup steps are done, checked on the phone (re-checked whenever the app comes back to the front). */
@Composable
fun rememberSetupDone(paired: Boolean): Set<SetupStep> {
    val ctx = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    return remember(tick, paired) {
        buildSet {
            if (paired) add(SetupStep.PAIRED)
            if (Notifier.canPost(ctx)) add(SetupStep.NOTIFICATIONS)
            if (PhoneCalendar.canRead(ctx)) add(SetupStep.CALENDAR)
            if (AssistSettings.isDefault(ctx)) add(SetupStep.ASSISTANT)
            if (Media.listenerEnabled(ctx)) add(SetupStep.MUSIC)
        }
    }
}

/** Row badges for More plus the dot on the tab: connections needing action, blocked notifications, an update. */
@Composable
fun rememberMoreBadges(vm: AppViewModel): Map<String, RowBadge> {
    val ctx = LocalContext.current
    val conn by vm.connections.state.collectAsStateWithLifecycle()
    val upd by vm.update.state.collectAsStateWithLifecycle()
    val srv by vm.server.state.collectAsStateWithLifecycle()
    val st by vm.state.collectAsStateWithLifecycle()
    val admin = Roles.isAdmin(st.status?.role) && st.status?.features?.get("instances") == true
    var tick by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++; vm.connections.refresh(); if (admin) vm.server.refresh() }
    return remember(tick, conn.statuses, upd.info, srv.overview, admin) {
        BadgeLogic.compute(
            connectionsNeedAction = conn.statuses.any { (k, st) -> st.chip(permissionOk(ctx, k)) == io.github.jarvis.companion.connections.Chip.NEEDS_ACTION },
            notificationsBlocked = !Notifier.canPost(ctx),
            updateReady = upd.info != null,
            systemIssues = if (admin) srv.issues else 0,
        )
    }
}

@Composable
internal fun BadgeChip(badge: RowBadge) {
    val color = if (badge == RowBadge.NEEDS_YOU) Jarvis.Warn else Jarvis.Accent
    Text(
        stringResource(if (badge == RowBadge.NEEDS_YOU) R.string.badge_needs_you else R.string.badge_new),
        Modifier.background(color.copy(alpha = 0.16f), Jarvis.Pill).padding(horizontal = 8.dp, vertical = 2.dp),
        style = MaterialTheme.typography.labelSmall, color = color,
    )
}

/** One compact list row: title, subtitle that wraps instead of being cut, optional badge, chevron. */
@Composable
@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
internal fun MoreRow(title: String, sub: String, badge: RowBadge?, icon: ImageVector? = null, onLongClick: (() -> Unit)? = null, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth()
            .then(if (onLongClick != null) Modifier.combinedClickable(onClick = onClick, onLongClick = onLongClick) else Modifier.clickable(onClick = onClick))
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) {
            Icon(icon, null, Modifier.size(22.dp), tint = Jarvis.Accent)
            Spacer(Modifier.width(12.dp))
        }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
            Text(sub, style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
        }
        if (badge != null) {
            BadgeChip(badge)
            Spacer(Modifier.width(8.dp))
        }
        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = Jarvis.TextMuted)
    }
}

/** An inset group: a small header (optionally with a trailing action) over rows in one rounded surface. */
@Composable
internal fun MoreGroup(title: String, trailing: (@Composable () -> Unit)? = null, rows: @Composable () -> Unit) {
    Column(Modifier.padding(horizontal = 16.dp)) {
        Row(Modifier.fillMaxWidth().padding(start = 4.dp, top = 14.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            MonoLabel(title.uppercase(), Modifier.weight(1f))
            trailing?.invoke()
        }
        Column(Modifier.fillMaxWidth().glass()) { rows() }
    }
}

@Composable
internal fun Divide() = HorizontalDivider(Modifier.padding(start = 14.dp), color = Jarvis.BorderSoft)

/** X15: instance, connection, server and app version in one tappable line; amber when the server cannot be reached. */
@Composable
internal fun StatusHeader(state: UiState, onClick: () -> Unit) {
    val ctx = LocalContext.current
    var vpn by remember { mutableStateOf(vpnActive(ctx)) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vpn = vpnActive(ctx) }
    val st = state.status
    var lastName by remember { mutableStateOf("") }
    if (st != null && st.instanceName.isNotEmpty()) lastName = st.instanceName
    val name = lastName.ifEmpty { stringResource(R.string.hdr_default_name) }
    val kind = HeaderLogic.kind(st != null, state.statusError != null, vpn)
    val broken = HeaderLogic.broken(kind)
    val app = remember { runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull() ?: "?" }
    val label = stringResource(
        when (kind) {
            HeaderKind.ONLINE -> R.string.hdr_online
            HeaderKind.CHECKING -> R.string.hdr_checking
            HeaderKind.OFFLINE -> R.string.hdr_offline
            HeaderKind.OFFLINE_NO_VPN -> R.string.hdr_offline_vpn
        },
    )
    val line = if (st != null) stringResource(R.string.hdr_line, name, label, st.version, app) else stringResource(R.string.hdr_line_short, name, label, app)
    val dot = when {
        broken -> Jarvis.Warn
        else -> st?.instanceArgb?.let { Color(it) } ?: Jarvis.Accent
    }
    // hidden debug: long-press the version line to cycle every orb state
    var orbGallery by remember { mutableStateOf(false) }
    if (orbGallery) androidx.compose.ui.window.Dialog(onDismissRequest = { orbGallery = false }) { OrbGallery() }
    Box(Modifier.padding(horizontal = 16.dp).padding(bottom = 4.dp)) {
        GlassCard(Modifier.fillMaxWidth(), onClick = onClick, onLongClick = { orbGallery = true }, border = if (broken) Jarvis.Warn else Jarvis.BorderSoft, padding = 12.dp) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                GlowDot(Modifier.size(10.dp), color = dot)
                Text(line, Modifier.weight(1f).padding(horizontal = 10.dp), style = MaterialTheme.typography.bodyMedium, color = if (broken) Jarvis.Warn else Jarvis.Text)
                Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = if (broken) Jarvis.Warn else Jarvis.TextMuted)
            }
        }
    }
}

/** X08: the first-run checklist; hides when everything is done or dismissed. */
@Composable
internal fun SetupCard(done: Set<SetupStep>, onStep: (SetupStep) -> Unit, onDismiss: () -> Unit) {
    val (d, total) = SetupLogic.progress(done)
    val labels = mapOf(
        SetupStep.PAIRED to R.string.setup_paired,
        SetupStep.NOTIFICATIONS to R.string.setup_notifications,
        SetupStep.CALENDAR to R.string.setup_calendar,
        SetupStep.ASSISTANT to R.string.setup_assistant,
        SetupStep.MUSIC to R.string.setup_music,
    )
    Box(Modifier.padding(horizontal = 16.dp, vertical = 6.dp)) {
        GlassCard(Modifier.fillMaxWidth(), padding = 0.dp, border = Jarvis.Border) {
            Column {
                Row(Modifier.padding(start = 14.dp, top = 8.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(R.string.setup_title), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
                        Text(stringResource(R.string.setup_progress, d, total), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                    }
                    IconButton(onClick = onDismiss) { Icon(Icons.Default.Close, stringResource(R.string.cd_setup_dismiss), tint = Jarvis.TextMuted) }
                }
                SetupStep.entries.forEach { step ->
                    val ok = step in done
                    Row(
                        Modifier.fillMaxWidth().clickable { onStep(step) }.padding(horizontal = 14.dp, vertical = 9.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        if (ok) Icon(Icons.Default.Check, null, Modifier.size(18.dp), tint = Jarvis.Ok)
                        else Box(Modifier.size(18.dp).padding(4.dp).background(Jarvis.TextMuted.copy(alpha = 0.5f), androidx.compose.foundation.shape.CircleShape))
                        Text(
                            stringResource(labels.getValue(step)),
                            Modifier.weight(1f).padding(start = 10.dp),
                            style = MaterialTheme.typography.bodyMedium,
                            color = if (ok) Jarvis.TextMuted else Jarvis.Text,
                        )
                        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = Jarvis.TextMuted)
                    }
                }
            }
        }
    }
}

/** X20: search over the settings pages and the Connections cards, in a sheet opened from the Settings header. */
@OptIn(ExperimentalMaterial3Api::class, androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
internal fun HelpSheet(onSend: (String, String) -> Unit, onClose: () -> Unit) {
    var text by remember { mutableStateOf("") }
    var topic by remember { mutableStateOf("Other") }
    val labels = mapOf(
        "App" to R.string.help_topic_app, "Kitchen" to R.string.help_topic_kitchen, "Money" to R.string.help_topic_money,
        "Learning" to R.string.help_topic_learning, "Lidl" to R.string.help_topic_lidl, "Calendar" to R.string.help_topic_calendar,
        "Other" to R.string.help_topic_other,
    )
    ModalBottomSheet(onDismissRequest = onClose, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp).padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedTextField(
                text, { if (it.length <= HelpRequest.MAX_TEXT) text = it }, Modifier.fillMaxWidth(),
                label = { Text(stringResource(R.string.help_whats_wrong)) }, minLines = 3, maxLines = 6,
            )
            androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                HelpRequest.TOPICS.forEach { t ->
                    androidx.compose.material3.FilterChip(
                        selected = topic == t, onClick = { topic = t },
                        label = { Text(stringResource(labels.getValue(t))) },
                    )
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                androidx.compose.material3.TextButton(onClick = onClose) { Text(stringResource(R.string.cancel)) }
                androidx.compose.material3.Button(onClick = { onSend(topic, text) }, enabled = HelpRequest.canSend(text, topic)) {
                    Text(stringResource(R.string.ui_send))
                }
            }
        }
    }
}

/** The searchable settings pages and Connections cards (titles localized), shared by the Apps search and the Settings page. */
@Composable
fun settingsEntries(): List<SettingsEntry> {
    val tConn = stringResource(R.string.page_connections)
    val kw = mapOf(
        MorePage.CONNECTIONS to stringResource(R.string.search_kw_connections),
        MorePage.NOTIFICATIONS to stringResource(R.string.search_kw_notifications),
        Sections.CUSTOMIZE to stringResource(R.string.search_kw_customize),
        FrontPages.SETTINGS to stringResource(R.string.front_search_kw),
        MorePage.LANGUAGE to stringResource(R.string.search_kw_language),
        MorePage.APPEARANCE to stringResource(R.string.search_kw_appearance),
        MorePage.MAP_STYLE to stringResource(R.string.search_kw_map_style),
        MorePage.ASSISTANT to stringResource(R.string.search_kw_assistant),
        MorePage.UPDATE to stringResource(R.string.search_kw_update),
    )
    val titles = mapOf(
        MorePage.CONNECTIONS to tConn,
        MorePage.NOTIFICATIONS to stringResource(R.string.page_notifications),
        FrontPages.SETTINGS to stringResource(R.string.front_page_title),
        Sections.CUSTOMIZE to stringResource(R.string.page_customize),
        MorePage.LANGUAGE to stringResource(R.string.page_language),
        MorePage.APPEARANCE to stringResource(R.string.page_appearance),
        MorePage.MAP_STYLE to stringResource(R.string.page_map_style),
        MorePage.ASSISTANT to stringResource(R.string.more_assistant),
        MorePage.UPDATE to stringResource(R.string.page_update),
    )
    val cards = listOf("calendar", "health", "location", "music", "contacts", "hue", "home", "mail", "lidl", "driving")
    val cardTitles = cards.associateWith { stringResource(connCardTitleRes(it)) }
    return buildList {
        // the bottom bar exists in the classic layout only
        titles.filterKeys { it != Sections.CUSTOMIZE || FrontStore.screen == StartScreen.CLASSIC }.forEach { (id, title) -> add(SettingsEntry(id, title, kw.getValue(id))) }
        cards.forEach { add(SettingsEntry(CONN_PREFIX + it, "$tConn › ${cardTitles.getValue(it)}")) }
    }
}

/** Opens a settings-search hit: a settings page, a Connections card, or the system assistant picker. */
@Composable
fun rememberOpenSetting(vm: AppViewModel, open: (String) -> Unit): (String) -> Unit {
    val ctx = LocalContext.current
    return { id ->
        when {
            id == MorePage.ASSISTANT -> AssistSettings.open(ctx)
            id.startsWith(CONN_PREFIX) -> when (val t = EntryPoints.resolve(id)) {
                is NavTarget.Page -> open(t.id) // Health: the full page
                else -> { vm.connections.openSheet(id.removePrefix(CONN_PREFIX)); open(MorePage.CONNECTIONS) }
            }
            else -> open(id)
        }
    }
}

/** The Settings page of Apps: Connections, Notifications, Customize, Language, Appearance, Map style, Assistant, Update (+ System for the admin), with its own search. */
@Composable
fun SettingsPage(
    vm: AppViewModel,
    state: UiState,
    open: (String) -> Unit,
    openDashboard: ((String) -> Unit)?,
    badges: Map<String, RowBadge>,
    runCommand: (String) -> Unit,
    update: io.github.jarvis.companion.update.UpdateInfo?,
) {
    val ctx = LocalContext.current
    val installed = remember { runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull() ?: "?" }
    val entries = settingsEntries()
    val go = rememberOpenSetting(vm, open)
    var query by remember { mutableStateOf("") }
    val tConn = stringResource(R.string.page_connections)
    val tNotif = stringResource(R.string.page_notifications)
    val tCustom = stringResource(R.string.page_customize)
    val tLang = stringResource(R.string.page_language)
    val tAppear = stringResource(R.string.page_appearance)
    val tMap = stringResource(R.string.page_map_style)
    val tAssistant = stringResource(R.string.more_assistant)
    val tUpdate = stringResource(R.string.page_update)
    var whoSees by remember { mutableStateOf(false) }
    if (whoSees) WhoSeesWhat(vm.us::privacyPage) { whoSees = false }
    OutlinedTextField(
        query, { query = it }, Modifier.fillMaxWidth(),
        placeholder = { Text(stringResource(R.string.search_hint), color = Jarvis.TextMuted) },
        leadingIcon = { Icon(Icons.Default.Search, null, tint = Jarvis.Accent) },
        singleLine = true, keyboardOptions = KeyboardOptions.Default,
    )
    if (query.isNotBlank()) {
        val hits = SettingsSearch.match(query, entries)
        if (hits.isEmpty()) Text(stringResource(R.string.search_none), Modifier.padding(12.dp), color = Jarvis.TextMuted)
        hits.forEach { e ->
            Text(
                e.title,
                Modifier.fillMaxWidth().clickable { go(e.id) }.padding(horizontal = 8.dp, vertical = 12.dp),
                style = MaterialTheme.typography.bodyLarge, color = Jarvis.Text,
            )
        }
        return
    }
    Column(Modifier.fillMaxWidth().glass()) {
        MoreRow(tConn, stringResource(R.string.more_connections_sub), badges[MorePage.CONNECTIONS]) { open(MorePage.CONNECTIONS) }
        Divide()
        MoreRow(tNotif, stringResource(R.string.more_notifications_sub), badges[MorePage.NOTIFICATIONS]) { open(MorePage.NOTIFICATIONS) }
        Divide()
        MoreRow(stringResource(R.string.front_page_title), stringResource(R.string.front_page_sub), null) { open(FrontPages.SETTINGS) }
        Divide()
        if (FrontStore.screen == StartScreen.CLASSIC) {
            MoreRow(tCustom, stringResource(R.string.more_customize_sub), null) { open(Sections.CUSTOMIZE) }
            Divide()
        }
        MoreRow(tLang, stringResource(if (AppLocale.current(ctx) == AppLanguage.DE) R.string.lang_de else R.string.lang_en) + " · " + stringResource(R.string.more_language_sub), null) { open(MorePage.LANGUAGE) }
        Divide()
        if (state.status?.features?.get("household") == true) {
            MoreRow(stringResource(R.string.wsw_title), stringResource(R.string.wsw_sub), null) { whoSees = true }
            Divide()
        }
        MoreRow(tAppear, stringResource(R.string.more_appearance_sub), null) { open(MorePage.APPEARANCE) }
        Divide()
        MoreRow(tMap, stringResource(R.string.more_map_style_sub), null) { open(MorePage.MAP_STYLE) }
        Divide()
        MoreRow(tAssistant, stringResource(R.string.more_assistant_sub), null) { AssistSettings.open(ctx) }
        Divide()
        MoreRow(
            tUpdate,
            if (update != null) stringResource(R.string.more_update_sub_ready, installed, update.version) else stringResource(R.string.more_update_sub_current, installed),
            badges[MorePage.UPDATE],
        ) { open(MorePage.UPDATE) }
    }
    val role = state.status?.role
    val systemEntries = Roles.systemEntries(role)
    var confirmNight by remember { mutableStateOf<String?>(null) }
    confirmNight?.let { cmd ->
        AlertDialog(
            onDismissRequest = { confirmNight = null },
            title = { Text(stringResource(R.string.night_start_title)) },
            text = { Text(stringResource(R.string.night_start_text)) },
            confirmButton = { TextButton({ confirmNight = null; runCommand(cmd) }) { Text(stringResource(R.string.night_start_yes)) } },
            dismissButton = { TextButton({ confirmNight = null }) { Text(stringResource(R.string.night_start_no)) } },
        )
    }
    if (state.status != null && systemEntries.isNotEmpty()) {
        MonoLabel(stringResource(R.string.group_system).uppercase(), Modifier.padding(top = 10.dp, start = 4.dp))
        Column(Modifier.fillMaxWidth().glass()) {
            systemEntries.forEachIndexed { i, e ->
                if (i > 0) Divide()
                val (title, sub) = when (e) {
                    Roles.SystemEntry.INSTANCES -> R.string.sys_instances to R.string.sys_instances_sub
                    Roles.SystemEntry.NIGHT -> R.string.sys_night to R.string.sys_night_sub
                    Roles.SystemEntry.NIGHT_START -> R.string.sys_night_start to R.string.sys_night_start_sub
                    Roles.SystemEntry.ERRORS -> R.string.sys_errors to R.string.sys_errors_sub
                    Roles.SystemEntry.USAGE -> R.string.sys_usage to R.string.sys_usage_sub
                    Roles.SystemEntry.UPDATES -> R.string.sys_updates to R.string.sys_updates_sub
                }
                val badge = if (e == Roles.SystemEntry.INSTANCES) badges[BadgeLogic.SYSTEM_INSTANCES] else null
                MoreRow(stringResource(title), stringResource(sub), badge) {
                    when {
                        e.page != null -> open(MorePage.UPDATE)
                        e.dashboardPath != null -> openDashboard?.invoke(e.dashboardPath) ?: runCommand("/instances")
                        e.command != null && e.confirm -> confirmNight = e.command
                        e.command != null -> runCommand(e.command)
                    }
                }
            }
        }
    }
}

/** Small per-install preferences of the Apps tab (setup card, migration card, recents, favourites). */
class MorePrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("more_tab", Context.MODE_PRIVATE)
    private val dismissed = mutableStateOf(prefs.getBoolean("setup_dismissed", false))
    private val migration = mutableStateOf(prefs.getBoolean("apps_migration_dismissed", false))
    private val recent = mutableStateOf(KeyList.decode(prefs.getString("recent", null)).filter(AppItem::known))
    private val favs = mutableStateOf(KeyList.decode(prefs.getString("favourites", null)).filter(AppItem::known))

    /** The one-time "More is now Apps" card. */
    var migrationDismissed: Boolean
        get() = migration.value
        set(v) {
            migration.value = v
            prefs.edit().putBoolean("apps_migration_dismissed", v).apply()
        }

    /** Last opened areas/tools ([AppItem] keys), newest first, local only. */
    val recents: List<String> get() = recent.value
    fun opened(key: String) {
        recent.value = KeyList.push(recent.value, key)
        prefs.edit().putString("recent", KeyList.encode(recent.value)).apply()
    }

    val favourites: List<String> get() = favs.value
    fun toggleFavourite(key: String) {
        favs.value = KeyList.toggle(favs.value, key)
        prefs.edit().putString("favourites", KeyList.encode(favs.value)).apply()
    }

    var setupDismissed: Boolean
        get() = dismissed.value
        set(v) {
            dismissed.value = v
            prefs.edit().putBoolean("setup_dismissed", v).apply()
        }
}

/** A More sub-page with a back row (the arrow returns to the previous place, [onCrumb] to the More list); [content] scrolls unless [scroll] is false (the dashboard WebView). */
@Composable
fun MoreSubPage(title: String, onBack: (() -> Unit)?, modifier: Modifier = Modifier, scroll: Boolean = true, onCrumb: (() -> Unit)? = onBack, content: @Composable () -> Unit) {
    Column(modifier.fillMaxSize()) {
        val inPanel = io.github.jarvis.companion.ui.front.LocalInPanel.current // title and way back are in the panel's bar
        // Breadcrumb "More › Page": the first part leads back to the More list.
        if (onBack != null && !inPanel) {
            val more = stringResource(R.string.tab_more)
            val crumbBack = stringResource(R.string.crumb_back_to_more)
            Row(Modifier.padding(start = 16.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    more, Modifier.clickable(onClickLabel = crumbBack, onClick = onCrumb ?: onBack).padding(vertical = 4.dp),
                    style = MaterialTheme.typography.labelMedium, color = Jarvis.Accent,
                )
                Text(" › $title", style = MaterialTheme.typography.labelMedium, color = Jarvis.TextMuted, maxLines = 1)
            }
        }
        if (!inPanel) Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            if (onBack != null) IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.back), tint = Jarvis.Accent) }
            Text(title, Modifier.padding(start = if (onBack == null) 12.dp else 0.dp), style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
        }
        if (scroll) {
            val scrollState = rememberScrollState()
            ScrollToTopOnRetap(scrollState)
            Column(
                Modifier.weight(1f).fillMaxWidth().verticalScroll(scrollState).padding(horizontal = 16.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) { content() }
        } else {
            Column(Modifier.weight(1f).fillMaxWidth()) { content() }
        }
    }
}

@Composable
fun TabIconDot(selected: Boolean) {
    GlowDot(Modifier.size(if (selected) 14.dp else 10.dp), color = if (selected) Jarvis.Accent else Jarvis.TextMuted)
}

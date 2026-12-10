package io.github.jarvis.companion.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.QuickActions
import io.github.jarvis.companion.ui.tools.Tool
import io.github.jarvis.companion.ui.tools.ToolAction
import io.github.jarvis.companion.ui.tools.ToolPinStore
import io.github.jarvis.companion.ui.tools.ToolsScreen

private const val TAB_COUNT = 4

private object Tab {
    const val JARVIS = 0
    const val TODAY = 1
    const val HOME = 2
    const val MORE = 3
}

@Composable
fun CompanionApp(vm: AppViewModel) {
    val state by vm.state.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableIntStateOf(Tab.JARVIS) }
    var page by rememberSaveable { mutableStateOf<String?>(null) }
    val snackbar = remember { SnackbarHostState() }
    val pager = rememberPagerState(initialPage = tab) { TAB_COUNT }
    // Bottom bar / code → pager (animated); a finished swipe → tab.
    LaunchedEffect(tab) { if (pager.currentPage != tab) pager.animateScrollToPage(tab) }
    LaunchedEffect(pager.settledPage) { if (pager.targetPage == pager.settledPage) tab = pager.settledPage }
    val server = state.serverUrl
    val homeOn = state.status?.features?.get("home") == true
    val dashboard = if (state.paired && server != null) rememberDashboardHost(vm, server) else null
    val openDashboard: ((String) -> Unit)? = dashboard?.let { host ->
        { path: String -> host.open(path); tab = Tab.MORE; page = MorePage.DASHBOARD }
    }

    val appCtx = LocalContext.current
    val pins = remember(appCtx) { ToolPinStore(appCtx) }
    var kitchenTab by rememberSaveable { mutableIntStateOf(0) }
    val openTool: (Tool) -> Unit = { t ->
        when (val a = t.action) {
            is ToolAction.Page -> { kitchenTab = a.kitchenTab; page = a.page; tab = Tab.MORE }
            is ToolAction.Dashboard -> openDashboard?.invoke(a.path)
            is ToolAction.GoTab -> tab = when (a.tab) { "today" -> Tab.TODAY; "home" -> Tab.HOME; else -> Tab.JARVIS }
            is ToolAction.Send -> { tab = Tab.JARVIS; vm.send(a.text) }
            is ToolAction.Prefill -> { tab = Tab.JARVIS; vm.prefill(a.text) }
            is ToolAction.Start -> vm.launch(a.launch)
        }
    }
    val openTools = { kitchenTab = 0; page = MorePage.TOOLS; tab = Tab.MORE }
    DisposableEffect(server, openDashboard) {
        LinkOpener.base = if (state.paired) server else null
        LinkOpener.inApp = openDashboard
        onDispose { LinkOpener.inApp = null }
    }

    // Back: viewer > dashboard history > More sub-page > back to the Jarvis tab (later handlers win).
    BackHandler(enabled = state.paired && tab != Tab.JARVIS && page == null) { tab = Tab.JARVIS }
    BackHandler(enabled = tab == Tab.MORE && page != null) { page = null }
    BackHandler(enabled = tab == Tab.MORE && page == MorePage.DASHBOARD && dashboard?.canGoBack == true) { dashboard?.web?.goBack() }
    BackHandler(enabled = state.viewer != null) { vm.closeViewer() }

    // Notifications, shortcuts, tile, widgets and Today "chat" rows land on the Jarvis tab.
    LaunchedEffect(state.openMessageId) {
        if (state.openMessageId != null) tab = Tab.JARVIS
    }
    LaunchedEffect(state.launch) {
        if (state.launch != null) tab = Tab.JARVIS
    }
    LaunchedEffect(state.goTo) {
        when (state.goTo) {
            "today" -> tab = Tab.TODAY
            "home" -> tab = Tab.HOME
            "jarvis" -> tab = Tab.JARVIS
            "shopping" -> { page = MorePage.KITCHEN; tab = Tab.MORE }
            "learn", "learn_session" -> {
                if (state.goTo == "learn_session") vm.learn.requestStart()
                page = MorePage.LEARN; tab = Tab.MORE
            }
            else -> return@LaunchedEffect
        }
        vm.wentTo()
    }
    LaunchedEffect(state.error) {
        state.error?.let {
            snackbar.showSnackbar(it)
            vm.dismissError()
        }
    }

    CompositionLocalProvider(LocalUriHandler provides remember(appCtx) { LinkOpener.uriHandler(appCtx) }) {
    Box(Modifier.fillMaxSize().jarvisBackground()) {
        Scaffold(
            containerColor = Color.Transparent,
            contentColor = Jarvis.Text,
            snackbarHost = { SnackbarHost(snackbar) },
            bottomBar = { if (state.paired) BottomBar(pager.targetPage) { if (it == Tab.MORE && tab == Tab.MORE) page = null; tab = it } },
        ) { padding ->
            val mod = Modifier.padding(padding)
            if (!state.paired) {
                PairScreen(state, vm, mod)
            } else {
                // Swipe between bottom-bar tabs; an open More sub-page (Kitchen, Dashboard, …) or file viewer pins the pager.
                HorizontalPager(
                    state = pager,
                    modifier = mod,
                    beyondViewportPageCount = 1,
                    userScrollEnabled = state.viewer == null && !(tab == Tab.MORE && page != null),
                    key = { it },
                ) { t ->
                    Box(Modifier.fillMaxSize()) {
                    when (t) {
                        Tab.JARVIS -> ChatScreen(state, vm, onTab = { name ->
                            tab = when (name) {
                                QuickActions.TAB_HOME -> Tab.HOME
                                QuickActions.TAB_TODAY -> Tab.TODAY
                                else -> tab
                            }
                        }, pins = pins, onTool = openTool, onAllTools = openTools)
                        Tab.TODAY -> TodayScreen(vm.today, learn = if (state.status?.features?.get("learning") == true) vm.learn else null, onOpenLearn = { page = MorePage.LEARN; tab = Tab.MORE }, onChat = vm::prefill, onSend = vm::send, jobs = state.jobs, onCancelJob = vm::cancelJob)
                        Tab.HOME -> if (homeOn) {
                            HomeScreen(vm.home)
                        } else {
                            Column {
                                ScreenTitle("Home", "Lights")
                                Text(
                                    "Smart home is off on the server (smarthome.enabled).",
                                    Modifier.padding(horizontal = 16.dp),
                                    color = Jarvis.TextMuted,
                                )
                            }
                        }
                        else -> MorePane(state, vm, page, { page = it }, openDashboard, dashboard, pins, openTool, kitchenTab)
                    }
                    }
                }
            }
            state.viewer?.let { FileViewer(it, vm) }
            state.share?.let { ShareSheet(it, state.upload, vm) }
        }
    }
    }
}

@Composable
private fun MorePane(
    state: UiState,
    vm: AppViewModel,
    page: String?,
    setPage: (String?) -> Unit,
    openDashboard: ((String) -> Unit)?,
    dashboard: DashboardHost?,
    pins: ToolPinStore,
    openTool: (Tool) -> Unit,
    kitchenTab: Int,
) {
    val back = { setPage(null) }
    when (page) {
        null -> MoreScreen(state, setPage, openDashboard)
        MorePage.TOOLS -> MoreSubPage(MorePage.title(page), back, scroll = false) {
            ToolsScreen(state.status?.features.orEmpty(), pins, openTool)
        }
        MorePage.DASHBOARD -> if (dashboard != null) {
            MoreSubPage(MorePage.title(page), back, scroll = false) { DashboardScreen(dashboard) }
        } else {
            MoreScreen(state, setPage, openDashboard)
        }
        MorePage.HEALTH -> MoreSubPage(MorePage.title(page), back) {
            HealthSection(vm, state.status?.features?.get("health"), openDashboard?.let { { it("/health-data") } })
        }
        MorePage.KITCHEN -> if (state.status?.features?.get("kitchen") == true) {
            MoreSubPage(MorePage.title(page), back, scroll = false) { KitchenScreen(vm.kitchen, initialTab = kitchenTab) }
        } else {
            MoreScreen(state, setPage, openDashboard)
        }
        MorePage.LEARN -> if (state.status?.features?.get("learning") == true) {
            MoreSubPage(MorePage.title(page), back, scroll = false) {
                LearnScreen(vm.learn, onChat = { vm.prefill(it) })
            }
        } else {
            MoreScreen(state, setPage, openDashboard)
        }
        MorePage.LOCATION -> MoreSubPage(MorePage.title(page), back) { LocationSection(vm) }
        MorePage.CAR -> MoreSubPage(MorePage.title(page), back) { CarSection() }
        MorePage.NOTIFICATIONS -> MoreSubPage(MorePage.title(page), back) { NotificationsSection(vm) }
        else -> MoreSubPage(MorePage.title(page), back, scroll = false) { StatusScreen(state, vm) }
    }
}

@Composable
private fun BottomBar(tab: Int, select: (Int) -> Unit) {
    val colors = NavigationBarItemDefaults.colors(
        selectedIconColor = Jarvis.Accent,
        selectedTextColor = Jarvis.Accent,
        unselectedIconColor = Jarvis.TextMuted,
        unselectedTextColor = Jarvis.TextMuted,
        indicatorColor = Jarvis.SurfaceStrong,
    )
    NavigationBar(containerColor = Color(0xCC07090D), contentColor = Jarvis.Text, tonalElevation = 0.dp) {
        NavigationBarItem(
            tab == Tab.JARVIS,
            { select(Tab.JARVIS) },
            { TabIconDot(tab == Tab.JARVIS) },
            label = { TabLabel("Jarvis") },
            colors = colors,
        )
        item(tab, Tab.TODAY, Icons.Default.DateRange, "Today", colors, select)
        item(tab, Tab.HOME, Icons.Default.Home, "Home", colors, select)
        item(tab, Tab.MORE, Icons.Default.Menu, "More", colors, select)
    }
}

@Composable
private fun androidx.compose.foundation.layout.RowScope.item(
    tab: Int,
    me: Int,
    icon: ImageVector,
    label: String,
    colors: androidx.compose.material3.NavigationBarItemColors,
    select: (Int) -> Unit,
) = NavigationBarItem(tab == me, { select(me) }, { Icon(icon, null) }, label = { TabLabel(label) }, colors = colors)

@Composable
private fun TabLabel(text: String) = Text(text.uppercase(), style = Jarvis.Label.copy(fontSize = MaterialTheme.typography.labelSmall.fontSize))

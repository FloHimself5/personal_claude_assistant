package io.github.jarvis.companion.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.ui.Alignment
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Icon
import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.InboxLogic
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.jarvis.companion.data.Roles
import io.github.jarvis.companion.ui.front.FrontHost
import io.github.jarvis.companion.ui.front.FrontPages
import io.github.jarvis.companion.ui.front.FrontSettingsPage
import io.github.jarvis.companion.ui.front.FrontStore
import io.github.jarvis.companion.ui.front.MoreList
import io.github.jarvis.companion.ui.front.SIDE_ORB_SPACE
import io.github.jarvis.companion.ui.front.StartScreen
import io.github.jarvis.companion.ui.front.TalkEffects
import io.github.jarvis.companion.ui.front.rememberJarvisTalk
import io.github.jarvis.companion.ui.tools.Tool
import io.github.jarvis.companion.ui.tools.LauncherPins
import io.github.jarvis.companion.ui.tools.ToolAction
import io.github.jarvis.companion.ui.tools.ToolRegistry
import io.github.jarvis.companion.ui.tools.ToolPinStore

import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.ui.input.pointer.PointerEventPass
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.runtime.rememberUpdatedState
import io.github.jarvis.companion.ui.kit.LineIcons
import io.github.jarvis.companion.ui.kit.SnackbarHost
import androidx.compose.ui.unit.sp
@Composable
fun CompanionApp(vm: AppViewModel) {
    val state by vm.state.collectAsStateWithLifecycle()
    val appCtx = LocalContext.current
    val store = remember(appCtx) { SectionStore(appCtx) }
    // Where the user is and where they came from (Back); tab and page are what is on screen now.
    remember(appCtx) { FrontStore.init(appCtx) }
    val newLayout = FrontStore.screen == StartScreen.NEW
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val focus = remember { SettingsFocus() }
    val retap = remember { TabRetap() }
    val server = state.serverUrl
    val dashboard = if (state.paired && server != null) rememberDashboardHost(vm, server) else null
    // the front page shows the right tiles (the bar its tabs) at once from what the server offered last time
    val status = state.status ?: if (state.paired) vm.savedStatus else null
    val features = status?.features
    val admin = Roles.isAdmin(status?.role)
    val avail: (String) -> Boolean = { Sections.available(it, features, dashboard != null, admin) }
    // Pinned sections (user's choice) + More, always last; the pager only covers these.
    val pinned = store.pinned(avail)
    // The new layout has no bar: the front page is the only "tab", every section is a page.
    val tabs = if (newLayout) FRONT_TABS else pinned + Sections.MORE
    var nav by rememberSaveable(stateSaver = NavStackSaver) { mutableStateOf(NavStack(NavState(tabs.first(), null))) }
    val tab = nav.here.tab
    val page = nav.here.page
    val tabsNow = rememberUpdatedState(tabs)
    val pager = rememberPagerState(initialPage = tabs.indexOf(tab).coerceAtLeast(0)) { tabsNow.value.size }
    val start = NavState(tabs.first(), null)
    LaunchedEffect(tabs) { nav = nav.fit(tabs) }
    // Bottom bar / code -> pager (animated); a finished swipe -> tab.
    LaunchedEffect(tab, tabs) { val i = tabs.indexOf(tab); if (!newLayout && i >= 0 && pager.currentPage != i) pager.animateScrollToPage(i) }
    LaunchedEffect(pager.settledPage) {
        if (!newLayout && pager.targetPage == pager.settledPage) tabsNow.value.getOrNull(pager.settledPage)?.let { nav = nav.tab(nav.here.copy(tab = it)) }
    }
    // Open a section: its tab when pinned, else a sub-page of More (deep links, widgets, tools).
    // Every entry point (deep link, notification, tool, search, card) goes through EntryPoints: Health is a full page.
    var runTool: (String) -> Unit = {} // set below: tools and pages open each other
    var kitchenTab by rememberSaveable { mutableIntStateOf(0) }
    var kitchenAsk by rememberSaveable { mutableIntStateOf(0) }
    val pageUnknown = stringResource(R.string.card_open_unknown)
    val open: (String) -> Unit = { raw ->
        val id = when (val t = EntryPoints.resolve(raw)) {
            is NavTarget.Conn -> { vm.connections.openSheet(t.card); MorePage.CONNECTIONS }
            is NavTarget.System -> { io.github.jarvis.companion.assist.AssistSettings.open(appCtx); null }
            is NavTarget.Tool -> { runTool(t.id); null }
            is NavTarget.Page -> t.id.takeIf(EntryPoints::known) ?: null.also { scope.launch { snackbar.showSnackbar(pageUnknown) } }
        }
        if (id == MorePage.KITCHEN) kitchenTab = 0 // the shopping list, unless openKitchen asks for more
        (EntryPoints.resolve(raw) as? NavTarget.Page)?.let { focus.ask(it.id, it.section) }
        if (id != null) nav = nav.go(if (id == Sections.MORE) NavState(id, null) else if (id in tabs) nav.here.copy(tab = id) else NavState(Sections.MORE, id))
    }
    val openKitchen: (Int) -> Unit = { t -> open(MorePage.KITCHEN); kitchenTab = t; kitchenAsk++ }
    val openDashboard: ((String) -> Unit)? = dashboard?.let { host ->
        { path: String -> host.open(path); open(MorePage.DASHBOARD) }
    }

    // Windows lie in the order they come up. After the phone was turned the pages (and their sheets) are only built while the
    // first frame is laid out; what belongs on top of them waits until then.
    var pagesDrawn by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { repeat(2) { androidx.compose.runtime.withFrameNanos { } }; pagesDrawn = true }

    val talk = rememberJarvisTalk(vm)
    if (newLayout && state.paired) TalkEffects(vm, state, talk)
    // Sends something and shows the answer: beside the orb over the open section, or in the chat (classic).
    val ask: (String) -> Unit = { text -> if (newLayout) talk.send(text) else { open(Sections.JARVIS); vm.send(text) } }

    val badges = if (state.paired) rememberMoreBadges(vm) else emptyMap()
    val inboxUi by vm.inbox.state.collectAsStateWithLifecycle()
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { if (state.paired) vm.inbox.refresh() }
    LaunchedEffect(state.status?.features?.get("inbox")) { vm.inbox.refresh() }
    val inboxCount = inboxUi.count
    val pins = remember(appCtx) { ToolPinStore(appCtx) }
    pins.admin = admin
    var toolSheet by rememberSaveable { mutableStateOf<String?>(null) }
    // "Lights off" / "Leaving home": all lights off at once, Undo puts them back as they were.
    val lightsDone = stringResource(R.string.ts_lights_off_done)
    val lightsAlready = stringResource(R.string.ts_lights_already_off)
    val undoLabel = stringResource(R.string.ts_undo)
    val lightsOff: () -> Unit = {
        scope.launch {
            launch { vm.plugs.allOff() }
            val before = vm.home.allOff() ?: return@launch
            if (!before.anyOn) { snackbar.showSnackbar(lightsAlready); return@launch }
            val r = snackbar.showSnackbar(lightsDone, actionLabel = undoLabel, duration = androidx.compose.material3.SnackbarDuration.Long)
            if (r == androidx.compose.material3.SnackbarResult.ActionPerformed) vm.home.restore(before)
        }
    }
    val openTool: (Tool) -> Unit = { t ->
        when (val a = t.action) {
            is ToolAction.Page -> if (a.page == MorePage.KITCHEN) { vm.kitchen.enter(a.kitchenView); openKitchen(a.kitchenTab) } else open(a.page)
            is ToolAction.Dashboard -> openDashboard?.invoke(a.path)
            is ToolAction.GoTab -> open(when (a.tab) { "today" -> Sections.TODAY; "home" -> Sections.HOME; else -> Sections.JARVIS })
            is ToolAction.Send -> ask(appCtx.getString(a.textRes))
            is ToolAction.Prefill -> if (newLayout) talk.write(appCtx.getString(a.textRes)) else { open(Sections.JARVIS); vm.prefill(appCtx.getString(a.textRes)) }
            is ToolAction.Start -> vm.launch(a.launch)
            ToolAction.Vault -> io.github.jarvis.companion.vault.VaultActivity.open(appCtx)
            ToolAction.Drive -> io.github.jarvis.companion.car.DriveMode.screen = true
            is ToolAction.Sheet -> toolSheet = a.sheet.id
            ToolAction.LightsOff -> lightsOff()
        }
    }
    runTool = { id -> ToolRegistry.find(id)?.let(openTool) }
    // Cards and inbox items: every target goes through EntryPoints; unknown ones show a hint, never the chat.
    val openCard: (String) -> Unit = { name ->
        val linkId = InboxLogic.linkId(name)
        if (linkId != null) { vm.inbox.focus(linkId); open(Sections.INBOX) } else when (val route = EntryPoints.cardRoute(name)) {
            null -> scope.launch { snackbar.showSnackbar(pageUnknown) }
            "mealplan", "recipes", "paperwork" -> vm.goTo(route)
            else -> open(route)
        }
    }
    // from a tile or the More list a section shows its first level, not the mail, list or folder of last time
    val openFresh: (String) -> Unit = { id ->
        when (id) {
            Sections.POST -> vm.post.leave()
            MorePage.FILES -> vm.files.home()
            MorePage.LISTS -> vm.lists.close()
        }
        open(id)
    }
    val openTools = { open(if (newLayout) FrontPages.ALL_APPS else Sections.MORE) } // the Tools screen is the Apps tab now
    val appsHost = AppsHost(open, openTool, remember(appCtx) { MorePrefs(appCtx) }, store, avail, pins, state.status?.features.orEmpty(), admin, bar = !newLayout)
    // launcher shortcuts follow the pins (re-published when pins, features or role change)
    val pinnedNow = pins.pinned(state.status?.features.orEmpty())
    LaunchedEffect(pinnedNow.map { it.id }, state.paired) {
        if (state.paired) LauncherPins.publish(appCtx, pinnedNow)
    }
    DisposableEffect(server, openDashboard) {
        LinkOpener.base = if (state.paired) server else null
        LinkOpener.inApp = openDashboard
        LinkOpener.deepLink = { url -> if (EntryPoints.parseLink(url) != null) open(url.removePrefix(EntryPoints.SCHEME)) }
        onDispose { LinkOpener.inApp = null; LinkOpener.deepLink = null }
    }

    // Back: dashboard history > the place visited before > the first tab (later handlers win).
    val goBack: () -> Unit = { nav.back(start)?.let { nav = it.fit(tabs) } }
    // The arrow on a page is the same press as Back: it closes what is open in the page first.
    val presses = androidx.activity.compose.LocalOnBackPressedDispatcherOwner.current?.onBackPressedDispatcher
    val pressBack: () -> Unit = { presses?.onBackPressed() ?: goBack() }
    val onSubPage = tab == Sections.MORE && page != null
    BackHandler(enabled = state.paired && !onSubPage && nav.canGoBack(start), onBack = goBack)
    val (backProgress, backEdge) = SubPageBackHandler(state.paired && onSubPage, goBack)
    BackHandler(enabled = page == MorePage.DASHBOARD && tab == Sections.MORE && dashboard?.canGoBack == true) { dashboard?.web?.goBack() }
    BackHandler(enabled = tab == MorePage.DASHBOARD && dashboard?.canGoBack == true) { dashboard?.web?.goBack() }

    // Notifications, shortcuts, tile, widgets and Today "chat" rows land on the Jarvis tab.
    // What is asked for from outside must not come up under a sheet, a file or a dialog that is still open.
    val closeLayers = {
        vm.closeViewer(); toolSheet = null; vm.closeReceiptCard()
        io.github.jarvis.companion.car.DriveMode.screen = false
    }
    // one jump per message: the id stays until the chat has found the message, a turned phone must not jump again
    var jumpedTo by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(state.openMessageId) {
        if (state.openMessageId != null && state.openMessageId != jumpedTo) { closeLayers(); open(Sections.JARVIS) }
        jumpedTo = state.openMessageId
    }
    LaunchedEffect(state.launch) {
        if (state.launch == null) return@LaunchedEffect
        closeLayers()
        // on the conversation its own text field takes the words, not a second box over it
        if (nav.here.place == Sections.JARVIS && (state.launch == Launch.KEYBOARD || state.launch == Launch.CHAT)) return@LaunchedEffect
        if (!newLayout) return@LaunchedEffect open(Sections.JARVIS)
        val draft = state.draft
        when (state.launch) {
            Launch.VOICE -> if (!talk.recording) talk.start()
            Launch.KEYBOARD -> talk.write()
            Launch.CHAT -> when {
                draft != null -> { talk.write(draft); vm.draftUsed() }
                nav.here.place == Sections.JARVIS || !talk.follow() -> open(Sections.JARVIS)
            }
            else -> return@LaunchedEffect open(Sections.JARVIS) // memo and photo are carried out by the chat's composer
        }
        vm.launched()
    }
    LaunchedEffect(state.goTo) {
        if (state.goTo != null) closeLayers()
        when (state.goTo) {
            "today" -> open(Sections.TODAY)
            "home" -> open(Sections.HOME)
            "money" -> open(Sections.MONEY)
            "jarvis" -> open(Sections.JARVIS)
            "shopping" -> openKitchen(0)
            "recipes" -> openKitchen(2)
            "paperwork" -> open(MorePage.PAPERWORK)
            "did" -> open(MorePage.DID)
            "inbox" -> open(Sections.INBOX)
            "mealplan" -> { vm.kitchen.week.refresh(); openKitchen(3) }
            "post" -> open(Sections.POST)
            "learn", "learn_session" -> {
                if (state.goTo == "learn_session") vm.learn.requestStart()
                open(MorePage.LEARN)
            }
            "health", "training" -> open(state.goTo!!)
            else -> {
                val inboxId = InboxLogic.linkId(state.goTo)
                val tool = LauncherPins.toolIdOf(state.goTo)?.let(ToolRegistry::find)
                if (inboxId != null) { vm.inbox.focus(inboxId); open(Sections.INBOX) }
                else if (tool != null) openTool(tool)
                else state.goTo?.takeIf { it.startsWith(OPEN_PREFIX) }?.let { open(it.removePrefix(OPEN_PREFIX)) } ?: return@LaunchedEffect
            }
        }
        vm.wentTo()
    }
    state.askFile?.let { f ->
        val msg = stringResource(R.string.file_download_ask, io.github.jarvis.companion.files.FileKinds.sizeLabel(f.size))
        val act = stringResource(R.string.file_download)
        LaunchedEffect(f) {
            val r = snackbar.showSnackbar(msg, actionLabel = act, duration = androidx.compose.material3.SnackbarDuration.Long)
            if (r == androidx.compose.material3.SnackbarResult.ActionPerformed) vm.openAuto(f) else vm.dismissAskFile()
        }
    }
    LaunchedEffect(state.error) {
        state.error?.let {
            // without a connection the grey orb says it already; the message would only cover the lowest tiles
            if (newLayout && nav.here.place == Sections.FRONT && !state.connected && it == state.statusError) return@LaunchedEffect vm.dismissError()
            snackbar.showSnackbar(it)
            vm.dismissError()
        }
    }

    // Full-screen content of a section (shared by the pinned tabs and the More sub-pages).
    val content: @Composable (String) -> Unit = { id ->
        when (id) {
            Sections.JARVIS -> ChatScreen(
                state, vm,
                commands = CommandHost(
                    state.status?.features.orEmpty(), pins, openTool, openTools,
                    onSend = vm::send, onPrefill = vm::prefill, onSheet = { toolSheet = it.id },
                ),
                talk = talk.takeIf { newLayout },
            )
            Sections.TODAY -> TodayScreen(
                vm.today, brief = vm.brief,
                post = if (state.status?.features?.get("mail") == true) vm.post else null,
                health = if (state.status?.features?.get("health") == true) vm.healthSummary else null,
                learn = if (state.status?.features?.get("learning") == true) vm.learn else null,
                did = if (state.status?.features?.get("autonomy") == true) vm.autonomy else null,
                onChat = vm::prefill, onSend = vm::send, onAsk = ask,
                jobs = state.jobs, onRoute = { vm.launch(Launch.CHAT) },
                onOpen = openCard, onTodos = { toolSheet = ToolSheet.TODOS.id }, onTickTodo = vm.toolSheets::tick,
            )
            Sections.HOME -> HomeScreen(vm.home, plugs = vm.plugs, room = vm.room, onOpenConnections = { open(MorePage.CONNECTIONS) }, onLeaving = lightsOff)
            Sections.MONEY -> MoneyScreen(vm.money, contracts = if (state.status?.features?.get("contracts") == true) vm.contracts else null, onScanReceipt = vm::scanReceipt, onOpenReceipt = vm::openMoneyReceipt, onOpenContractDoc = vm::openContractDoc)
            Sections.INBOX -> InboxHost(vm.inbox, if (state.status?.features?.get("autonomy") == true) vm.autonomy else null, onOpen = openCard)
            Sections.POST -> PostScreen(vm.post)
            MorePage.DASHBOARD -> if (dashboard != null) DashboardScreen(dashboard)
            Sections.TRAINING -> TrainingScreen(vm.training)
            MorePage.HEALTH -> HealthPage(vm, state.status?.features, openDashboard?.let { { it("/health-data") } })
            MorePage.KITCHEN -> KitchenScreen(vm.kitchen, initialTab = kitchenTab, tabAsk = kitchenAsk, onAddExpense = vm.money::addOffer, weekOn = features?.get("mealplan") == true)
            MorePage.LEARN -> LearnScreen(vm.learn, onChat = { vm.prefill(it) }, onStartPlacement = { vm.sendInChat(it) })
            MorePage.NOTES -> NotesScreen(
                vm.notes, onOpenLists = if (state.status?.features?.get("lists") == true) ({ open(MorePage.LISTS) }) else null,
                ideasOn = features?.get("ideas") == true, learnedOn = features?.get("learned") == true,
            )
            MorePage.LISTS -> ListsScreen(vm.lists)
            MorePage.FILES -> FilesScreen(
                vm.files,
                onOpen = { vm.openFile("", it.filename.ifBlank { it.title }, it.mime, libraryId = it.id) },
                onChat = { if (nav.here.place == MorePage.FILES) open(Sections.JARVIS) }, // not when the person has gone on meanwhile
                onVault = { io.github.jarvis.companion.vault.VaultActivity.open(appCtx) },
            )
            MorePage.INTERESTS -> InterestsScreen(vm.interests)
            MorePage.US -> UsScreen(vm.us, household = features?.get("household") == true)
            MorePage.CAR -> CarSection()
            MorePage.SERVER -> ServerScreen(vm)
            MorePage.PAPERWORK -> PaperworkScreen(vm.paperwork)
            MorePage.DID -> AutonomyScreen(vm.autonomy)
        }
    }
    val native = setOf(Sections.JARVIS, Sections.TODAY, Sections.HOME, Sections.MONEY, Sections.INBOX, Sections.POST)
    // Pages that scroll themselves (lists, WebView, pager) vs. plain forms in a scroll column.
    val selfScroll = setOf(MorePage.SERVER, MorePage.DASHBOARD, MorePage.KITCHEN, MorePage.LEARN, MorePage.NOTES, MorePage.PAPERWORK, MorePage.DID, MorePage.LISTS, MorePage.US, MorePage.INTERESTS, MorePage.FILES) + native

    CompositionLocalProvider(LocalUriHandler provides remember(appCtx) { LinkOpener.uriHandler(appCtx) }, LocalSettingsFocus provides focus, LocalTabRetap provides retap) {
    if (state.paired && io.github.jarvis.companion.car.DriveMode.screen) DriveScreen(vm)
    Box(Modifier.fillMaxSize().jarvisBackground()) {
        Scaffold(
            containerColor = Color.Transparent,
            contentColor = Jarvis.Text,
            snackbarHost = { SnackbarHost(snackbar, Modifier.padding(bottom = if (newLayout && nav.here.place != Sections.FRONT) SIDE_ORB_SPACE else 0.dp)) },
            bottomBar = {
                if (state.paired && !newLayout) {
                    BottomBar(tabs, tabs.getOrNull(pager.targetPage) ?: tab, badges, inboxCount, { open(Sections.CUSTOMIZE) }) {
                        if (Navigation.retapScrolls(NavState(tab, page), it)) retap.fire(it)
                        val next = Navigation.onTabTap(NavState(tab, page), it)
                        nav = when {
                            it == tabs.first() -> nav.home(NavState(it, next.page))
                            it == tab -> nav.up(next) // More tapped again: out of the sub-page, back to the list
                            else -> nav.tab(next)
                        }
                    }
                }
            },
        ) { padding ->
            val mod = Modifier.padding(padding)
            if (!state.paired) {
                PairScreen(state, vm, mod)
            } else if (newLayout) {
                val inboxNow = inboxCount
                FrontHost(
                    vm, state, talk, nav, backProgress, avail, features.orEmpty(), padding,
                    title = { if (it == Sections.MORE) stringResource(R.string.front_more) else MorePage.title(it) },
                    open = open, openFresh = openFresh, openCard = openCard, goBack = pressBack, close = { nav = nav.home(start) }, say = { snackbar.showSnackbar(it) },
                ) { shown ->
                    if (shown == Sections.MORE) MoreList(avail, inboxNow, badges, openFresh)
                    else MorePane(state, vm, shown, pressBack, { open(it ?: Sections.MORE) }, openDashboard, badges, store, avail, content, selfScroll, appsHost, inboxCount, ask)
                }
            } else {
                val pages = rememberSaveableStateHolder()
                val visits = rememberVisits(nav)
                // Swipe between the pinned tabs; an open More sub-page or the file viewer pins the pager.
                HorizontalPager(
                    state = pager,
                    modifier = mod,
                    beyondViewportPageCount = 1,
                    userScrollEnabled = Navigation.pagerSwipeEnabled(state.viewer != null, SwipeGate.holds),
                    key = { tabsNow.value.getOrElse(it) { "x$it" } },
                ) { t ->
                    val id = tabsNow.value.getOrNull(t)
                    val slide = if (id == Sections.MORE && backProgress > 0f) {
                        Modifier.graphicsLayer {
                            translationX = backProgress * size.width * 0.15f * (if (backEdge == 0) 1 else -1)
                            alpha = 1f - 0.3f * backProgress
                        }
                    } else Modifier
                    Box(Modifier.fillMaxSize().then(slide)) {
                        CompositionLocalProvider(LocalTabId provides id, LocalPageActive provides (id == tab)) {
                        when {
                            id == null -> {}
                            id == Sections.MORE -> pages.SaveableStateProvider((page ?: id).let { it + "#" + (visits[it] ?: 0) }) { MorePane(state, vm, page, pressBack, { nav = if (it == null) nav.up(NavState(Sections.MORE, null)) else nav.go(NavState(Sections.MORE, it)) }, openDashboard, badges, store, avail, content, selfScroll, appsHost, inboxCount, ask) }
                            id in native -> content(id)
                            else -> MoreSubPage(MorePage.title(id), null, scroll = id !in selfScroll) { content(id) }
                        }
                        }
                    }
                }
            }
            if (state.paired && state.onboarding) OnboardingScreen(vm) { open(MorePage.CONNECTIONS) }
            if (state.paired) {
                androidx.compose.foundation.layout.Box(Modifier.padding(padding).fillMaxSize().then(if (newLayout) Modifier else Modifier.statusBarsPadding())) {
                    // front page: over the time and weather, so orb, line and tiles stay free; in a section: below its title bar
                    val onFront = newLayout && nav.here.place == Sections.FRONT
                    val banner = if (onFront) Modifier.align(Alignment.TopStart).padding(start = 12.dp, top = 10.dp, end = 76.dp)
                    else Modifier.align(Alignment.TopCenter).padding(top = if (newLayout) 64.dp else 40.dp)
                    SyncChip(vm, Modifier.align(Alignment.TopEnd).padding(top = if (newLayout) 58.dp else 2.dp, end = if (newLayout) 16.dp else 8.dp))
                    VpnBanner(vm, banner)
                    ServerDownBanner(vm, banner)
                    // an offer, never in the way: start page only, and not while one of the two above has something to say
                    if (state.connected && !state.onboarding && (onFront || (!newLayout && page == null && tab == tabs.first()))) {
                        UpdateBanner(vm.update, banner) { open(MorePage.UPDATE) }
                    }
                }
            }
            if (pagesDrawn) {
                state.viewer?.let { FileViewer(it, vm) }
                if (state.pairAsk > 0) PairAskDialog(state.pairAsk, vm::answerPair)
                QueueTroubleDialog()
                state.receiptCard?.let { ReceiptCardSheet(it, vm::closeReceiptCard) }
                ToolSheetHost(ToolSheet.of(toolSheet), vm, onRunBriefing = { ask("/routine run briefing") }) { toolSheet = null }
                state.share?.let { ShareSheet(it, state.upload, vm) }
            }
        }
    }
    }
}

@Composable
private fun MorePane(
    state: UiState,
    vm: AppViewModel,
    page: String?,
    back: () -> Unit,
    setPage: (String?) -> Unit,
    openDashboard: ((String) -> Unit)?,
    badges: Map<String, RowBadge>,
    store: SectionStore,
    avail: (String) -> Boolean,
    content: @Composable (String) -> Unit,
    selfScroll: Set<String>,
    host: AppsHost,
    inboxCount: Int,
    runCommand: (String) -> Unit,
) {
    val toList = { setPage(null) }
    val update = vm.update.state.collectAsStateWithLifecycle().value.info
    val root = @Composable { AppsScreen(vm, state, host, openDashboard.takeIf { avail(MorePage.DASHBOARD) }, badges, inboxCount, update = update) }
    val space = page?.let(Spaces::ofPage)
    when {
        page == null -> root()
        space != null -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { SpaceHub(space, host) }
        page == MorePage.SETTINGS -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { SettingsPage(vm, state, { setPage(it) }, openDashboard, badges, runCommand, update) }
        page == FrontPages.SETTINGS -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { FrontSettingsPage(avail) }
        page == Sections.CUSTOMIZE -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { CustomizeTabsScreen(store, avail) }
        page == MorePage.CONNECTIONS -> MoreSubPage(MorePage.title(page), back, onCrumb = toList, scroll = false) { ConnectionsScreen(vm) }
        page == MorePage.UPDATE -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { UpdateSection(vm.update) }
        page == MorePage.NOTIFICATIONS -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { NotificationsSection(vm) }
        page == MorePage.APPEARANCE -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { AppearanceSection() }
        page == MorePage.MAP_STYLE -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { MapStyleSection() }
        page == MorePage.LANGUAGE -> MoreSubPage(MorePage.title(page), back, onCrumb = toList) { LanguageSection(vm) }
        Sections.byId(page) != null ->
            // the dashboard is not offered to everybody, but a link into it (a report, the health data) still opens
            if (avail(page) || (page == MorePage.DASHBOARD && openDashboard != null)) MoreSubPage(MorePage.title(page), back, onCrumb = toList, scroll = page !in selfScroll) { content(page) }
            else Column {
                // opened by a link or notification but turned off / not on this server: say so instead of a silent jump
                Text(stringResource(R.string.page_unavailable, MorePage.title(page)), Modifier.padding(horizontal = 16.dp, vertical = 8.dp), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                root()
            }
        else -> root()
    }
}

@Composable
private fun BottomBar(tabs: List<String>, tab: String, badges: Map<String, RowBadge>, inboxCount: Int, onCustomize: () -> Unit, select: (String) -> Unit) {
    val colors = NavigationBarItemDefaults.colors(
        selectedIconColor = Jarvis.Text,
        selectedTextColor = Jarvis.Text,
        unselectedIconColor = Jarvis.TextMuted,
        unselectedTextColor = Jarvis.TextMuted,
        indicatorColor = Jarvis.Surface,
    )
    // A long press opens "Customize tabs"; the release is consumed so the item underneath does not also get a tap.
    NavigationBar(
        Modifier.pointerInput(Unit) {
            awaitEachGesture {
                awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                val up = withTimeoutOrNull(500) { waitForUpOrCancellation(PointerEventPass.Initial) }
                if (up == null) {
                    onCustomize()
                    do {
                        val e = awaitPointerEvent(PointerEventPass.Initial)
                        e.changes.forEach { it.consume() }
                    } while (e.changes.any { it.pressed })
                }
            }
        },
        containerColor = Jarvis.BgBottom, contentColor = Jarvis.Text, tonalElevation = 0.dp,
    ) {
        tabs.forEach { id ->
            val sec = Sections.byId(id)
            val sel = tab == id
            NavigationBarItem(
                sel,
                { select(id) },
                {
                    when {
                        id == Sections.MORE -> BadgedBox(badge = {
                            val n = InboxLogic.badge(inboxCount)
                            if (n != null) Badge(containerColor = Jarvis.Warn) { Text(n) }
                            else if (BadgeLogic.anyBadge(badges)) {
                                Badge(containerColor = if (badges.containsValue(RowBadge.NEEDS_YOU)) Jarvis.Warn else Jarvis.Accent)
                            }
                        }) { Icon(LineIcons.Apps, null) }
                        (id == Sections.TODAY || id == Sections.INBOX) && InboxLogic.badge(inboxCount) != null -> BadgedBox(badge = {
                            Badge(containerColor = Jarvis.Warn) { Text(InboxLogic.badge(inboxCount).orEmpty()) }
                        }) { if (sec?.icon == null) TabIconDot(sel) else Icon(sec.icon, null) }
                        sec?.icon == null -> TabIconDot(sel)
                        else -> Icon(sec.icon, null)
                    }
                },
                label = { TabLabel(if (id == Sections.MORE) stringResource(R.string.tab_more) else Sections.titleRes(id)?.let { stringResource(it) } ?: sec?.title ?: id) },
                colors = colors,
            )
        }
    }
}

@Composable
private fun TabLabel(text: String) = Text(text, style = Jarvis.Label.copy(fontSize = 12.sp), maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)

/** The "tabs" of the new layout: the front page, and More as the parent of every section. */
private val FRONT_TABS = listOf(Sections.FRONT, Sections.MORE)

/** Keeps the visited places across rotation and process death. */
private val NavStackSaver = androidx.compose.runtime.saveable.listSaver<NavStack, String>(
    save = { it.encode() },
    restore = { NavStack.decode(it) },
)

/** `goTo` names with this prefix carry an [EntryPoints] path (deep links from notifications and other apps). */
const val OPEN_PREFIX = "open:"

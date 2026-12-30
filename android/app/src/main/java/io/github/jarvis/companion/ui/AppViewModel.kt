package io.github.jarvis.companion.ui

import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.getValue
import io.github.jarvis.companion.R
import android.app.Application
import android.content.Intent
import android.os.Build
import android.os.SystemClock
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import android.webkit.CookieManager
import io.github.jarvis.companion.data.DashboardLinks
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ChatActions
import io.github.jarvis.companion.data.ChatRows
import io.github.jarvis.companion.data.MoneyOutbox
import io.github.jarvis.companion.data.MoneyReceipt
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.Jobs
import io.github.jarvis.companion.data.LiveJob
import io.github.jarvis.companion.data.Message
import io.github.jarvis.companion.data.parseJob
import io.github.jarvis.companion.data.PairLink
import io.github.jarvis.companion.data.Status
import io.github.jarvis.companion.data.ServerChange
import io.github.jarvis.companion.data.ServerChangeResult
import io.github.jarvis.companion.data.ServerProbe
import io.github.jarvis.companion.data.TokenStore
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.location.LocationController
import io.github.jarvis.companion.location.LocationSettings
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.health.HealthAccess
import io.github.jarvis.companion.health.HealthSync
import io.github.jarvis.companion.health.HealthWork
import io.github.jarvis.companion.notify.ConnectionController
import io.github.jarvis.companion.notify.EventService
import io.github.jarvis.companion.notify.EventStream
import io.github.jarvis.companion.notify.NotifySettings
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.plus
import okhttp3.Response
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import org.json.JSONObject
import io.github.jarvis.companion.files.Downloads
import io.github.jarvis.companion.files.FileCache
import io.github.jarvis.companion.files.AutoOpen
import io.github.jarvis.companion.data.FileRef
import io.github.jarvis.companion.files.FileKind
import io.github.jarvis.companion.files.FileKinds
import io.github.jarvis.companion.share.Destination
import io.github.jarvis.companion.share.ShareParser
import io.github.jarvis.companion.share.ShareRequest
import io.github.jarvis.companion.share.SharedItem
import io.github.jarvis.companion.share.StagedFile
import io.github.jarvis.companion.share.Staging
import io.github.jarvis.companion.notify.AppVisibility
import io.github.jarvis.companion.voice.AutoPlay
import io.github.jarvis.companion.voice.PttAction
import io.github.jarvis.companion.voice.PttPhase
import io.github.jarvis.companion.voice.SpeechPlayer
import io.github.jarvis.companion.voice.SpokenSettings
import io.github.jarvis.companion.voice.PushToTalk
import io.github.jarvis.companion.voice.VoiceRecorder
import io.github.jarvis.companion.widget.WidgetWork
import java.io.File
import java.io.IOException
import java.util.UUID
import io.github.jarvis.companion.data.QuietPrefs
import io.github.jarvis.companion.data.HelpRequest
import io.github.jarvis.companion.data.Roles

data class UiState(
    val paired: Boolean = false,
    val serverUrl: String? = null,
    val messages: List<Message> = emptyList(),
    val hasMore: Boolean = true,
    val typing: Boolean = false,
    val connected: Boolean = false,
    val lastSync: Long? = null,
    val status: Status? = null,
    val statusError: String? = null,
    val error: String? = null,
    val busy: Boolean = false,
    /** Pairing with another person or server: this many unsent changes would be deleted (0 = nothing to ask). */
    val pairAsk: Int = 0,
    /** A notification was tapped: show the chat at this message. */
    val openMessageId: String? = null,
    /** Share sheet (files/text from another app or the attach button) waiting for note + destination. */
    val share: ShareDraft? = null,
    /** Upload progress 0..1 while files are being sent; null when idle. */
    val upload: Float? = null,
    /** Shortcut / tile / widget request the chat screen should carry out once (keyboard, voice, …). */
    val launch: Launch? = null,
    /** Tab requested by a widget (`today`, `home`, `shopping`); consumed by [CompanionApp]. */
    val goTo: String? = null,
    val recording: Boolean = false,
    /** Push-to-talk on the orb: phase, start (elapsedRealtime) and memos still uploading. */
    val ptt: PttPhase = PttPhase.IDLE,
    val pttStartedAt: Long = 0L,
    val sending: Int = 0,
    /** Short hint under the orb ("Hold to talk"), cleared by the screen after a moment. */
    val voiceHint: String? = null,
    /** In-app file viewer (null = closed). */
    val viewer: ViewerState? = null,
    /** Native receipt card (a synced shop receipt's json); null = closed. */
    val receiptCard: io.github.jarvis.companion.data.ReceiptCardData? = null,
    /** Text to put into the chat composer once (Today rows, chips). */
    val draft: String? = null,
    /** Sub-agent jobs for the agents strip: active ones plus just-finished ones (✓ for a few seconds). */
    val jobs: List<LiveJob> = emptyList(),
    /** Right after QR pairing: home first, then the connect checklist (O01). */
    val onboarding: Boolean = false,
    /** A big file the server wants opened on the phone: asks "Download 45 MB?" first. */
    val askFile: FileRef? = null,
)

data class ShareDraft(
    val request: ShareRequest,
    val dest: Destination = Destination.ASK,
    val note: String = "",
    val busy: Boolean = false,
)

/** CHAT only switches to the chat tab. */
enum class Launch { CHAT, KEYBOARD, VOICE, MEMO, PHOTO }

data class ViewerState(
    val name: String,
    val kind: FileKind,
    val mime: String?,
    val file: File? = null,
    val error: String? = null,
)

class AppViewModel(app: Application) : AndroidViewModel(app) {
    private val store = TokenStore(app)
    private val _state = MutableStateFlow(UiState(paired = store.token != null, serverUrl = store.baseUrl))
    val state: StateFlow<UiState> = _state

    private var api: Api? = store.token?.let { Api(store.baseUrl!!, it) }
    @Volatile private var lastEventId: Long? = null
    @Volatile private var source: EventSource? = null
    private var reconnect: Job? = null
    private var backoffMs = 1_000L
    private var active = false

    /** Backstop: an error nobody caught in a controller's launch is logged, never a process crash. */
    private val safeScope = viewModelScope + kotlinx.coroutines.CoroutineExceptionHandler { _, e ->
        android.util.Log.w("Jarvis", "uncaught in view-model coroutine", e)
    }

    /** What was said or added while the server was unreachable; sent in order when it is back (`OfflineController`). */
    private val offlineQueue = io.github.jarvis.companion.data.OfflineQueue.shared(app)
    val offline: OfflineController = OfflineController(
        safeScope, { api }, offlineQueue,
        onChatSent = { upsert(it) },
        onSent = { outbox.markSynced() },
        onQueued = { io.github.jarvis.companion.data.OutboxWorker.schedule(app) },
    )

    init {
        offline.register(io.github.jarvis.companion.data.QueuedOp.CAPTURE) { a, op -> io.github.jarvis.companion.capture.CaptureOutbox.post(a, offlineQueue, op) }
    }

    /** Ids of messages deleted on this phone whose delete has not reached the server yet (kept out of the list). */
    private fun hiddenIds(): Set<String> =
        offline.queued(io.github.jarvis.companion.data.QueuedOp.CHAT_DELETE).map { it.text }.toSet()

    /** Durable uploads (photo, document, paperwork scan, voice memo) sent by WorkManager once there is a connection. */
    val uploads = io.github.jarvis.companion.data.UploadQueue.get(app)

    /** Last good server answers, so Lists, Notes and Training stay readable without a connection. */
    private val offlineCache = io.github.jarvis.companion.data.OfflineCache.shared(app)

    /** The figures of the front page's tiles: last saved ones first, then one small request after the other. */
    val front = io.github.jarvis.companion.ui.front.FrontController(safeScope, offlineCache) { path -> api?.rawFeed(path) }

    /** What the server offered last time: the front page shows the right tiles before the first answer. */
    val savedStatus: Status? by lazy {
        offlineCache.getJson(STATUS_CACHE)?.let { runCatching { io.github.jarvis.companion.data.parseStatus(it) }.getOrNull() }
    }

    /** Smart-home tab (Hue), shown when the server reports `features.home`. */
    val home = HomeController(safeScope, { api }, ::handleError)

    /** Plugs section of the Home tab (Shelly), hidden when the server has no `/plugs`. */
    val plugs = PlugsController(safeScope, { api }, ::handleError)

    /** The room picture of the Home tab; empty when the server has no room. */
    val room = HomeRoomController(safeScope, { api }, home, plugs, offlineCache, io.github.jarvis.companion.data.RoomPictureStore(java.io.File(app.filesDir, "home_rooms")))

    /** Kitchen page (shopping, stock, recipes, scan), shown when the server reports `features.kitchen`. */
    val kitchen = KitchenController(safeScope, { api }, ::handleError, app.appStrings(), { _state.value.status?.features?.get("expenses") == true }, offlineCache) { _state.value.status?.instanceName.orEmpty() }.also { it.offline = offline }

    /** Money tab (`/money/...`), shown when the server reports `features.expenses`. */
    val money: MoneyController = MoneyController(safeScope, { api }, MoneyOutbox(java.io.File(app.filesDir, "money_outbox.json")), app.appStrings()).also { it.watchNetwork(app); it.onSynced = { outbox.markSynced() } }

    /** Action inbox (`/inbox`), shown when the server reports `features.inbox`. */
    val inbox = InboxController(safeScope, { api }, { _state.value.status?.features?.get("inbox") == true }, { handleError(actionError(it)) })

    /** Paperwork page (`/paperwork/...`, `features.paperwork`): scan, review, file letters; deadlines. */
    val paperwork: PaperworkController = PaperworkController(safeScope, { api }) { inbox.refreshSoon() }.also { pw ->
        pw.queueScan = { files ->
            runCatching { uploads.enqueueFiles(io.github.jarvis.companion.data.UploadJob.PAPERWORK, files) { f -> if (f.name.endsWith(".pdf", true)) "application/pdf" else "image/jpeg" } }.isSuccess
        }
    }

    /** Everything queued for later (chat, shopping, notes, money, uploads) in one list: the sync chip and its sheet. */
    val outbox: io.github.jarvis.companion.data.OutboxHub = io.github.jarvis.companion.data.OutboxHub(
        listOf(offline, money.outboxSource, uploads), java.io.File(app.filesDir, "sync_stamp.txt"),
    )

    /** Learn page (`/learn/...`), shown when the server reports `features.learning`. */
    val learn = LearnController(safeScope, { api }, cache = offlineCache).also { it.offline = offline }

    /** Notes and journal page (`/notes*`), shown when the server reports `features.notes`. */
    val notes = NotesController(safeScope, { api }, offlineCache).also { it.offline = offline }

    /** Lists page (`/lists*`), shown when the server reports `features.lists`. */

    /** Us page (bucket list swipes, date night), shown when the server reports `features.us`. */
    val us = UsController(safeScope, { api })
    /** Contracts and subscriptions in Money (`/contracts...`), shown when the server reports `features.contracts`. */
    val contracts = ContractsController(safeScope, offlineCache) { api }
    /** Interests page (`/interests*`), shown when the server reports `features.interests`. */
    val interests = InterestsController(safeScope, { api }, offlineCache).also { it.offline = offline }
    /** Files page (`/library*`), shown when the server reports `features.files`; also feeds the Apps search and the Papers badge. */
    val files = FilesController(safeScope, { api }, offlineCache).also { f -> io.github.jarvis.companion.ui.AppsSearch.providers.removeAll { it is FilesController.Search }; io.github.jarvis.companion.ui.AppsSearch.providers.add(FilesController.Search(f)) }
    /** "Jarvis did" page and My day card (`/autonomy/...`), shown when the server reports `features.autonomy`. */
    val autonomy = AutonomyController(safeScope, { api })
    val lists = ListsController(safeScope, { api }, offlineCache).also { it.offline = offline }
    /** The workout being logged on this phone. */
    private val localWorkouts = io.github.jarvis.companion.data.LocalWorkoutStore(java.io.File(app.filesDir, "workouts_local.json"))

    /** Training in the Health page (`/workouts/...`), shown when the server reports `features.workouts`. */
    val training = TrainingController(
        safeScope, { api }, app.appStrings(),
        onRest = { end, secs -> io.github.jarvis.companion.notify.RestTimer.start(app, end, secs) },
        onRestCancel = { io.github.jarvis.companion.notify.RestTimer.cancel(app) },
        onFinished = { io.github.jarvis.companion.health.WorkoutWriter.write(app, it) },
        local = localWorkouts,
        cache = offlineCache,
    ).also { it.offline = offline }

    /** `/health/summary` for the Health page's Today tab and the My day card. */
    val healthSummary = HealthSummaryController(safeScope, { api }, offlineCache)

    /** Post tab (`/mail*`), shown when the server reports `features.mail`. */
    val post = PostController(
        safeScope, { api },
        drafts = io.github.jarvis.companion.data.MailDraftStore(java.io.File(app.filesDir, "mail_drafts.sealed"), io.github.jarvis.companion.data.KeystoreBox("companion_draft_key")),
    ) { inbox.refreshSoon() }.also { it.offline = offline }

    /** Self-update: checks `/app/update` on start/resume (at most every 6 h). */
    val update = io.github.jarvis.companion.update.UpdateController(app, safeScope) { api }

    /** Admin's Server tab (`/admin/instances`). */
    val server = ServerController(safeScope, { api })

    /** Verbindungen screen (`/connections`). */
    val connections = ConnectionsController(safeScope, { id, args -> AppLocale.wrap(getApplication()).getString(id, *args) }) { api }

    init {
        // the "Needs you" widget follows the app's inbox
        viewModelScope.launch { inbox.state.collect { if (it.loaded) io.github.jarvis.companion.widget.NeedsYou.show(getApplication(), it.items) } }
        // the "Jarvis board" widget shows the front page's figures and tiles
        viewModelScope.launch {
            kotlinx.coroutines.flow.combine(front.state, androidx.compose.runtime.snapshotFlow { io.github.jarvis.companion.ui.front.FrontStore.tiles }) { a, b -> a.facts to b }
                .distinctUntilChanged().drop(1).collectLatest {
                    kotlinx.coroutines.delay(2_000)
                    io.github.jarvis.companion.widget.BoardData.redraw(getApplication())
                }
        }
        viewModelScope.launch { io.github.jarvis.companion.notify.AppEvents.appUpdate.collect { update.check(force = true) } }
    }

    /** My day tab (`/today`: timeline, week, weather; last copy kept for offline; money balance when on). */
    val today = TodayController(
        safeScope, { api }, offlineCache,
        moneyOn = { _state.value.status?.features?.get("expenses") == true },
    )

    /** The brief on the Today tab (`/briefing/today`, section prefs, "for tomorrow"). */
    val brief = BriefController(safeScope, { api }, offlineCache, ::handleError)

    /** Native sheets behind the Apps tools: todos, commute, messages. */
    val toolSheets = ToolSheetsController(safeScope, { api }, offlineCache).also { it.offline = offline }

    // ---- pairing ----

    fun pair(link: PairLink) = pair(link.url, link.code)

    fun pair(url: String, code: String) {
        val base = url.trim().trimEnd('/')
        if (!base.startsWith("http")) return setError(str(R.string.vm_url_https))
        _state.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            try {
                val p = Api(base, null).pair(code.trim(), Build.MODEL ?: "Android")
                val same = (if (store.token != null) owner() else store.keptFor)?.matches(io.github.jarvis.companion.data.OutboxOwner(base, p.user)) == true
                val n = waiting()
                when {
                    same -> finishPair(base, p.token)
                    n == 0 -> { if (store.token != null) unpair(); finishPair(base, p.token) }
                    else -> { newPair = base to p.token; _state.update { it.copy(pairAsk = n) } } // someone else's, or not known: ask
                }
            } catch (e: Exception) {
                setError(if (e is ApiException && e.code == 401) "Code wrong, used or expired" else e.message ?: "$e")
            } finally {
                _state.update { it.copy(busy = false) }
            }
        }
    }

    /** Pairing that waits for the answer to [UiState.pairAsk]: server URL and token. */
    private var newPair: Pair<String, String>? = null

    /** Whose changes wait on this phone while it is paired. */
    private fun owner() = store.baseUrl?.let { io.github.jarvis.companion.data.OutboxOwner(it, offlineCache.getJson(STATUS_CACHE)?.optString("user").orEmpty()) }

    /** Changes on this phone that the server does not have yet, unsent mail replies included. */
    fun waiting(): Int = offline.state.value.pending.size + money.state.value.pending.size + uploads.index.all().size + post.state.value.unsent.size

    /** The waiting changes belong to another person or server: [drop] deletes them and pairs, else nothing changes. */
    fun answerPair(drop: Boolean) {
        val (base, token) = newPair ?: return
        newPair = null
        _state.update { it.copy(pairAsk = 0) }
        if (!drop) return
        unpair(keep = false)
        finishPair(base, token)
    }

    private fun finishPair(base: String, token: String) {
        store.save(base, token, Build.MODEL ?: "Android")
        store.keptFor = null
        api = Api(base, token)
        lastEventId = null
        _state.value = UiState(paired = true, serverUrl = base, onboarding = true)
        if (active) start()
    }

    /** Result of the last "Change server" check; the dialog shows it. */
    private val _serverChange = MutableStateFlow<ServerChangeResult?>(null)
    val serverChange: StateFlow<ServerChangeResult?> = _serverChange
    private val _serverChanging = MutableStateFlow(false)
    val serverChanging: StateFlow<Boolean> = _serverChanging

    fun resetServerChange() { _serverChange.value = null }

    /** Moves the phone to [input] without re-pairing: the token is kept, cache and outbox stay. */
    fun changeServer(input: String) {
        val token = store.token ?: return
        if (_serverChanging.value) return
        _serverChanging.value = true
        _serverChange.value = null
        viewModelScope.launch {
            try {
                val probe = object : ServerProbe {
                    override suspend fun healthz(url: String) = Api(url, token).serverHealthz()
                    override suspend fun authenticated(url: String) = Api(url, token).serverAuthCheck()
                }
                val result = ServerChange.check(input, store.baseUrl, probe)
                if (result is ServerChangeResult.Ok) applyServer(result.url, token)
                _serverChange.value = result
            } finally {
                _serverChanging.value = false
            }
        }
    }

    private fun applyServer(url: String, token: String) {
        store.save(url, token, store.deviceName ?: (Build.MODEL ?: "Android"))
        stopEvents()
        api = Api(url, token)
        lastEventId = null // event ids belong to the old server
        _state.update { it.copy(serverUrl = url, statusError = null) }
        io.github.jarvis.companion.notify.EventStream.restart()
        if (active) start() // flushes the outbox to the new server and reconnects the live link
    }

    /** [keep]: unsent changes stay on the phone and go out when the same person pairs with the same server again. */
    fun unpair(keep: Boolean = waiting() > 0) {
        val ctx = getApplication<Application>()
        store.keptFor = if (keep) store.keptFor ?: owner() else null
        LocationController.stop(ctx)
        LocationSettings.get(ctx).reset()
        ctx.stopService(Intent(ctx, EventService::class.java))
        EventStream.releaseAll()
        NotifySettings.get(ctx).reset()
        HealthWork.cancelAll(ctx)
        HealthSync.reset(ctx)
        io.github.jarvis.companion.connections.CalendarWork.cancelAll(ctx)
        io.github.jarvis.companion.connections.CalendarPrefs(ctx).clear()
        WidgetWork.cancelAll(ctx)
        viewModelScope.launch { runCatching { WidgetWork.redraw(ctx) } }
        stopEvents()
        talk?.reset() // unsent words belong to the person who typed them
        io.github.jarvis.companion.vault.VaultSession.lock() // and an open vault to the person who opened it
        kitchen.recipeAdd.close()
        kitchen.stockTake.close()
        kitchen.fridge.close()
        account++
        accounts.edit().putInt("n", account).apply()
        store.clear()
        offlineCache.clear() // cached pages belong to the server just left
        if (!keep) {
            offline.clear() // queued chat/note/list writes too
            io.github.jarvis.companion.capture.CaptureDraft(ctx).text = ""
            uploads.clearAll()
            localWorkouts.clear()
        }
        CookieManager.getInstance().removeAllCookies(null)
        api = null
        lastEventId = null
        home.clear()
        plugs.clear()
        room.clear()
        front.clear()
        kitchen.clear()
        money.clear(keepOutbox = keep)
        today.clear()
        brief.clear()
        learn.clear()
        notes.clear()
        lists.clear()
        us.clear()
        contracts.clear()
        interests.clear()
        files.clear()
        autonomy.clear()
        training.clear()
        post.clear(keepDrafts = keep)
        connections.clear()
        server.clear()
        _state.value = UiState()
    }

    // ---- lifecycle (called from the activity's onStart/onStop) ----

    fun resume() {
        active = true
        if (api != null) {
            val ctx = getApplication<Application>()
            LocationController.apply(ctx) // also starts/stops the background event connection
            if (HealthAccess.client(ctx) != null) {
                HealthWork.schedule(ctx)
                HealthWork.syncNow(ctx)
            }
            viewModelScope.launch {
                if (runCatching { WidgetWork.anyPlaced(ctx) }.getOrDefault(false)) {
                    WidgetWork.schedule(ctx)
                    WidgetWork.refreshNow(ctx, force = false)
                }
            }
            Staging.sweep(ctx)
            update.check()
            io.github.jarvis.companion.connections.CalendarWork.schedule(ctx)
            viewModelScope.launch { io.github.jarvis.companion.connections.PhoneCalendar.sync(ctx) }
        }
        start()
    }

    // ---- notifications / health ----

    fun openMessage(id: String) = _state.update { it.copy(openMessageId = id) }

    /** The message a notification pointed at is not in the conversation any more: stop looking for it. */
    fun messageGone(id: String) = _state.update { if (it.openMessageId == id) it.copy(openMessageId = null) else it }

    fun messageOpened() = _state.update { it.copy(openMessageId = null) }

    fun setBackgroundConnection(on: Boolean) {
        val ctx = getApplication<Application>()
        NotifySettings.get(ctx).setEnabled(on)
        ConnectionController.apply(ctx)
    }

    fun setQuietConnectionNotification(on: Boolean) {
        val ctx = getApplication<Application>()
        NotifySettings.get(ctx).quietNotification = on
        ConnectionController.apply(ctx) // EventService re-posts with the matching channel
    }

    /** Sync now (and start the periodic sync + backfill after permissions were granted). */
    fun healthSyncNow() {
        val ctx = getApplication<Application>()
        HealthWork.schedule(ctx)
        viewModelScope.launch {
            when (val r = HealthSync.sync(ctx)) {
                is HealthSync.Outcome.Failed -> setError(str(R.string.vm_health_sync, r.message))
                HealthSync.Outcome.Ok -> if (!HealthSync.backfillDone(ctx)) HealthWork.backfill(ctx)
            }
        }
    }

    fun pause() {
        active = false
        // app went to the background mid-recording: stop and discard (no recording behind the user's back)
        pttAbort()
        stopMemo(send = false)
        stopEvents()
        // switch the launcher icon only now: some launchers drop and re-add the icon on a change
        runCatching { LauncherIcon.applyCurrent(getApplication()) }
    }

    private fun start() {
        if (api == null) return
        money.flush()
        offline.flush()
        uploads.resume()
        refreshStatus()
        refreshJobs()
        if (lastEventId == null) loadLatest() else connectEvents()
    }

    private fun loadLatest() = viewModelScope.launch {
        val a = api ?: return@launch
        try {
            val raw = a.messagesRaw()
            offlineCache.put(CHAT_CACHE, raw)
            val (msgs, last) = a.parseMessagesPage(raw)
            lastEventId = last
            _state.update { s ->
                val local = ChatRows.localKept(s.messages)
                val queued = offline.chatMessages().filter { q -> local.none { it.id == q.id } && msgs.none { it.clientMsgId == q.clientMsgId } }
                s.copy(messages = (msgs + local + queued).filterNot { it.id in hiddenIds() }.sortedBy { it.order }, hasMore = msgs.size >= 50, error = null)
            }
            synced()
            connectEvents()
        } catch (e: Exception) {
            showCachedHistory(a)
            handleError(e)
            scheduleReconnect()
        }
    }

    /** Offline at start: the last cached page of the conversation (plus what is queued to send) instead of an empty chat. */
    private fun showCachedHistory(a: Api) {
        if (_state.value.messages.any { !it.pending }) return
        val raw = offlineCache.get(CHAT_CACHE) ?: return
        val msgs = runCatching { a.parseMessagesPage(raw).first }.getOrNull() ?: return
        _state.update { s ->
            val queued = offline.chatMessages().filter { q -> msgs.none { it.clientMsgId == q.clientMsgId } }
            s.copy(messages = (msgs + queued).filterNot { it.id in hiddenIds() }.sortedBy { it.order })
        }
    }

    fun loadOlder() = viewModelScope.launch {
        val a = api ?: return@launch
        val oldest = _state.value.messages.firstOrNull { !it.pending }?.id ?: return@launch
        try {
            val (msgs, _) = a.messages(before = oldest)
            _state.update { s -> s.copy(messages = merge(s.messages, msgs), hasMore = msgs.size >= 50) }
        } catch (e: Exception) {
            handleError(e)
        }
    }

    /** Sends the app's language to the server once per change (its notification texts follow it). */
    fun syncLanguage() {
        val a = api ?: return
        val ctx = getApplication<Application>()
        if (!AppLocale.needsSync(ctx)) return
        viewModelScope.launch {
            val tag = AppLocale.current(ctx)
            runCatching { a.setAppLanguage(tag) }.onSuccess { AppLocale.markSynced(ctx, tag) }
        }
    }

    fun refreshStatus() = viewModelScope.launch {
        val a = api ?: return@launch
        try {
            val raw = a.statusJson()
            offlineCache.put(STATUS_CACHE, raw)
            val st = io.github.jarvis.companion.data.parseStatus(raw)
            _state.update { it.copy(status = st, statusError = null) }
            Appearance.updateInstanceColor(st.instanceColor)
            syncLanguage()
            synced()
        } catch (e: Exception) {
            // no signal: keep the last known features, so offline pages (Training, Lists, Notes) stay reachable
            val known = if (io.github.jarvis.companion.data.OfflineLogic.isOffline(e)) {
                _state.value.status ?: offlineCache.getJson(STATUS_CACHE)?.let { runCatching { io.github.jarvis.companion.data.parseStatus(it) }.getOrNull() }
            } else null
            _state.update { it.copy(status = known, statusError = e.message ?: "$e") }
            if (e is ApiException && e.code == 401) handleError(e)
        }
    }

    // ---- sub-agent jobs ----

    /** Reloads the agents strip (after (re)connecting; events only carry changes). */
    fun refreshJobs() = viewModelScope.launch {
        val a = api ?: return@launch
        if (_state.value.status?.features?.get("jobs") == false) return@launch
        try {
            val list = Jobs.fromList(a.jobs(activeOnly = true, receivedAt = SystemClock.elapsedRealtime()))
            _state.update { s -> s.copy(jobs = list + s.jobs.filter { j -> !j.active && list.none { it.id == j.id } }) }
        } catch (_: Exception) { // older server without /jobs, or offline: keep what we have
        }
    }

    fun cancelJob(id: String) {
        val a = api ?: return
        viewModelScope.launch {
            try {
                a.cancelJob(id)
            } catch (e: Exception) {
                handleError(if (e is ApiException && e.code == 409) Exception("That task already finished") else e)
            }
        }
    }

    private fun onJobEvent(json: JSONObject) {
        val job = parseJob(json, SystemClock.elapsedRealtime())
        if (job.id.isEmpty()) return
        _state.update { s -> s.copy(jobs = Jobs.apply(s.jobs, job)) }
        if (!job.active) {
            viewModelScope.launch {
                delay(Jobs.FINISHED_SHOW_MS)
                _state.update { s -> s.copy(jobs = s.jobs.filterNot { it.id == job.id && !it.active }) }
            }
        }
    }

    // ---- chat ----

    fun send(text: String) {
        val body = text.trim()
        if (body.isEmpty()) return
        val a = api ?: return setError(str(R.string.vm_not_paired))
        val clientId = UUID.randomUUID().toString()
        val local = Message("local:$clientId", "user", body, System.currentTimeMillis() / 1000.0, clientId, pending = true)
        _state.update { it.copy(messages = it.messages + local) }
        // not connected: keep it on the phone and send it when the server is back
        if (!_state.value.connected) return queueChat(local)
        viewModelScope.launch {
            try {
                val stored = a.chat(body, clientId)
                upsert(stored)
            } catch (e: Exception) {
                if (io.github.jarvis.companion.data.OfflineLogic.isOffline(e)) return@launch queueChat(local)
                _state.update { s -> s.copy(messages = ChatRows.markFailed(s.messages, local.id)) }
                handleError(e)
            }
        }
    }

    /** Stop button: cancels the turn Jarvis is working on. Needs the server (nothing to stop offline). */
    fun stopTurn() {
        val a = api ?: return
        if (!_state.value.connected) return
        viewModelScope.launch {
            try {
                a.chatStop()
                _state.update { it.copy(typing = false) }
            } catch (e: Exception) {
                handleError(e)
            }
        }
    }

    /** Regenerate: sends the last user message again (queued like any message when offline). */
    fun regenerate() {
        val s = _state.value
        if (!ChatActions.canRegenerate(s.messages, s.typing)) return
        ChatActions.lastUserText(s.messages)?.let { send(it) }
    }

    /** Retry a failed message: drop the failed copy and send its text again. */
    fun retrySend(m: Message) {
        if (!m.failed) return
        _state.update { s -> s.copy(messages = s.messages.filterNot { it.id == m.id }) }
        send(m.text)
    }

    /**
     * Delete one message. Unsent local ones (queued or failed) just disappear, a stored one goes through the
     * offline queue (`DELETE /messages/{id}`, sent now or when the server is back) and vanishes at once.
     */
    fun deleteMessage(m: Message) {
        _state.update { s -> s.copy(messages = s.messages.filterNot { it.id == m.id }) }
        if (m.id.startsWith("local:")) {
            m.clientMsgId?.let { offline.drop(it) }
            return
        }
        offline.submit(io.github.jarvis.companion.data.QueuedOp.CHAT_DELETE, "cd:${m.id}", m.id)
    }

    /** Remove a failed message without resending. */
    fun discardFailed(m: Message) = _state.update { s -> s.copy(messages = s.messages.filterNot { it.id == m.id }) }

    private fun queueChat(local: Message) {
        offline.enqueue(io.github.jarvis.companion.data.QueuedOp.CHAT, local.text, local.clientMsgId!!)
        _state.update { s -> s.copy(messages = s.messages.map { if (it.id == local.id) it.copy(queued = true) else it }) }
    }

    /**
     * User instances: "Get help from <admin>". Sends the person's description and topic to `POST /help-request`;
     * the server attaches the status note (versions, connection) and routes it to the admin. No chat content.
     */
    fun askAdmin(topic: String, text: String, done: (Boolean) -> Unit) {
        val a = api ?: return done(false)
        if (!HelpRequest.canSend(text, topic)) return done(false)
        viewModelScope.launch { done(runCatching { a.helpRequest(topic, text) }.isSuccess) }
    }

    /** Quiet hours / digest times from the server (`GET /app/notifications`); null when it cannot be reached. */
    fun loadQuiet(done: (QuietPrefs?) -> Unit) {
        val a = api ?: return done(null)
        viewModelScope.launch { done(runCatching { a.notificationPrefs() }.getOrNull()) }
    }

    /** Saves quiet hours / digest times; [done] gets the stored values or the server's error text. */
    fun saveQuiet(p: QuietPrefs, done: (QuietPrefs?, String?) -> Unit) {
        val a = api ?: return done(null, null)
        viewModelScope.launch {
            runCatching { a.setNotificationPrefs(p) }
                .onSuccess { done(it, null) }
                .onFailure { done(null, it.message ?: "$it") }
        }
    }

    fun tapAction(message: Message, actionId: String) {
        if (actionId.startsWith("say:")) return send(actionId.removePrefix("say:"))
        val a = api ?: return
        viewModelScope.launch {
            try {
                a.action(message.id, actionId)
            } catch (e: Exception) {
                handleError(actionError(e))
            }
        }
    }

    // ---- sharing / uploads ----

    fun startShare(req: ShareRequest) {
        if (!_state.value.paired) return setError(str(R.string.pair_first))
        _state.update { it.copy(share = ShareDraft(req)) }
    }

    /** Files picked in the chat (photo picker, file picker, camera) go through the same sheet. */
    fun attach(uris: List<String>, mime: String? = null) {
        if (uris.isNotEmpty()) startShare(ShareRequest("", uris.take(ShareParser.MAX_FILES).map { SharedItem(it, mime) }))
    }

    /** A receipt photo (Money > Scan receipt) goes through the normal share sheet, preset to "Add as expense". */
    fun scanReceipt(uri: String) {
        attach(listOf(uri), "image/*")
        editShare(dest = Destination.RECEIPT)
    }

    /** Thumbs on a reply (tapping the same thumb again clears it); shown at once, undone when the server refuses. */
    fun rate(m: Message, rating: Int) {
        val a = api ?: return
        val next = if (m.rating == rating) 0 else rating
        upsert(m.copy(rating = next))
        viewModelScope.launch {
            try {
                a.chatFeedback(m.id, next)
            } catch (e: Exception) {
                upsert(m)
                handleError(e)
            }
        }
    }

    fun editShare(dest: Destination? = null, note: String? = null) = _state.update { s ->
        s.copy(share = s.share?.let { d -> d.copy(dest = dest ?: d.dest, note = note ?: d.note) })
    }

    fun cancelShare() = _state.update { it.copy(share = null) }

    fun submitShare() {
        val d = _state.value.share ?: return
        if (d.busy) return
        if (ShareParser.toVault(d.dest, d.note, d.request.items.isNotEmpty())) return shareVault(d)
        if (d.dest == Destination.RECIPE && _state.value.status?.features?.get("kitchen") == true) return shareRecipe(d)
        if (d.dest == Destination.PAPERWORK && _state.value.status?.features?.get("paperwork") == true && d.request.items.any(ShareParser::isScan)) return sharePaperwork(d)
        val text = ShareParser.message(d.dest, d.note, d.request.text)
        if (d.request.items.isEmpty()) {
            if (text.isBlank()) return cancelShare()
            send(text)
            _state.update { it.copy(share = null) }
            return
        }
        val ctx = getApplication<Application>()
        _state.update { it.copy(share = d.copy(busy = true)) }
        viewModelScope.launch {
            var staged: List<StagedFile> = emptyList()
            try {
                staged = Staging.stage(ctx, d.request.items, uploadCap())
                val m = uploadWithRetry(staged, text)
                val waiting = _state.value.share != null // closed meanwhile: the person has gone on, no jump into the chat
                _state.update { it.copy(share = null) }
                upsert(m)
                if (waiting) openMessage(m.id)
            } catch (e: Exception) {
                if (io.github.jarvis.companion.data.OfflineLogic.isOffline(e) && staged.isNotEmpty() && queueUpload(staged, text)) {
                    _state.update { it.copy(share = null) }
                    return@launch
                }
                _state.update { s -> s.copy(share = s.share?.copy(busy = false)) }
                handleError(e)
            } finally {
                Staging.discard(staged)
            }
        }
    }

    /**
     * Vault: the files never go through `/upload`. The vault screen unlocks if needed (or sets the vault up),
     * encrypts on the phone and posts only a "Saved 'x' to the vault 🔒" note to the chat.
     */
    private fun shareVault(d: ShareDraft) {
        _state.update { it.copy(share = null) }
        io.github.jarvis.companion.vault.VaultActivity.import(getApplication(), d.request.items.map { it.uri }, d.request.text, tellChat = true)
    }

    /** "Save as recipe": photos or the link/text go straight to a recipe draft; the Recipes tab opens on its review. */
    private fun shareRecipe(d: ShareDraft) {
        val ctx = getApplication<Application>()
        val images = ShareParser.recipeFiles(d.request.items)
        val text = listOf(d.note.trim(), d.request.text.trim()).filter { it.isNotEmpty() }.joinToString("\n")
        _state.update { it.copy(share = d.copy(busy = true)) }
        viewModelScope.launch {
            try {
                val staged = if (images.isEmpty()) emptyList() else Staging.stage(ctx, images, uploadCap())
                kitchen.recipeAdd.fromShare(text, staged.map { it.file }) // deletes the staged files when done
                _state.update { it.copy(share = null) }
                goTo("recipes")
            } catch (e: Exception) {
                _state.update { s -> s.copy(share = s.share?.copy(busy = false)) }
                handleError(e)
            }
        }
    }

    /** "File letter": a shared PDF or page images go straight to a paperwork draft; the Paperwork page opens on its review. */
    private fun sharePaperwork(d: ShareDraft) {
        val ctx = getApplication<Application>()
        val items = d.request.items.filter(ShareParser::isScan).take(ShareParser.MAX_FILES)
        _state.update { it.copy(share = d.copy(busy = true)) }
        viewModelScope.launch {
            try {
                val staged = Staging.stage(ctx, items, uploadCap())
                paperwork.scan(staged.map { it.file }) // deletes the staged files when the server answered
                _state.update { it.copy(share = null) }
                goTo("paperwork")
            } catch (e: Exception) {
                _state.update { s -> s.copy(share = s.share?.copy(busy = false)) }
                handleError(e)
            }
        }
    }

    /** No connection: copy the files into the durable upload queue (the caller deletes its temp files). */
    private fun queueUpload(files: List<StagedFile>, text: String, kind: String? = null): Boolean = runCatching {
        val k = kind ?: if (files.all { it.mime.startsWith("image/") }) io.github.jarvis.companion.data.UploadJob.PHOTO else io.github.jarvis.companion.data.UploadJob.DOCUMENT
        uploads.enqueue(k, files, text)
    }.isSuccess

    /** The server's upload cap (asks `/status` when not loaded yet); throws when uploads are off. */
    private suspend fun uploadCap(): Long {
        val st = _state.value.status ?: runCatching { api?.status() }.getOrNull()?.also { st ->
            _state.update { it.copy(status = st) }
        }
        if (st != null && st.features["upload"] == false) throw IOException("Uploads are off on the server (media.enabled)")
        return st?.maxUploadBytes?.takeIf { it > 0 } ?: DEFAULT_UPLOAD_CAP
    }

    /** Upload with progress; retries network errors, 429 and 5xx twice (same client id → no duplicates). */
    private suspend fun uploadWithRetry(files: List<StagedFile>, text: String): Message {
        val a = api ?: throw ApiException(401, "Not paired")
        val cid = UUID.randomUUID().toString()
        var wait = 2_000L
        try {
            repeat(3) { attempt ->
                try {
                    _state.update { it.copy(upload = 0f) }
                    return a.upload(files, text, cid) { sent, total ->
                        if (total > 0) _state.update { it.copy(upload = sent.toFloat() / total) }
                    }
                } catch (e: Exception) {
                    val retry = when (e) {
                        is ApiException -> e.code == 429 || e.code >= 500
                        is IOException -> true
                        else -> false
                    }
                    if (!retry || attempt == 2) throw e
                    delay(wait)
                    wait *= 3
                }
            }
            error("unreachable")
        } finally {
            _state.update { it.copy(upload = null) }
        }
    }

    // ---- voice memo ----

    private val recorder = VoiceRecorder(app)

    fun startMemo() {
        if (ptt.active) return
        try {
            recorder.start()
            _state.update { it.copy(recording = true) }
        } catch (e: Exception) {
            setError(str(R.string.vm_cant_record, e.message ?: e))
        }
    }

    /** Stops recording; `send` uploads the memo (the server transcribes it), else it is discarded. */
    fun stopMemo(send: Boolean) {
        if (!_state.value.recording) return
        val f = if (send) recorder.stop() else { recorder.cancel(); null }
        _state.update { it.copy(recording = false) }
        if (!send) return
        if (f == null) return setError(str(R.string.vm_too_short))
        uploadMemo(f)
    }

    private fun uploadMemo(f: File) {
        _state.update { it.copy(sending = it.sending + 1) }
        viewModelScope.launch {
            val staged = listOf(Staging.local(f, f.name, "audio/mp4"))
            try {
                upsert(uploadWithRetry(staged, ""))
            } catch (e: Exception) {
                if (!(io.github.jarvis.companion.data.OfflineLogic.isOffline(e) && queueUpload(staged, "", io.github.jarvis.companion.data.UploadJob.VOICE))) handleError(e)
            } finally {
                Staging.discard(staged)
                _state.update { it.copy(sending = (it.sending - 1).coerceAtLeast(0)) }
            }
        }
    }

    // ---- push-to-talk (orb) ----

    private val ptt = PushToTalk()

    /** Finger down on the orb; returns the action so the screen can ask for the mic or tick the haptics. */
    fun pttDown(permitted: Boolean): PttAction {
        val a = ptt.down(SystemClock.elapsedRealtime(), permitted, busy = _state.value.recording)
        if (a == PttAction.Start) {
            try {
                recorder.start()
            } catch (e: Exception) {
                ptt.startFailed()
                setError(str(R.string.vm_cant_record, e.message ?: e))
                return PttAction.None
            }
        }
        syncPtt()
        return a
    }

    /** Returns true when the finger crossed the cancel threshold (either way). */
    fun pttMove(distance: Float, threshold: Float): Boolean = ptt.move(distance, threshold).also { if (it) syncPtt() }

    fun pttUp() = finishPtt(ptt.up(SystemClock.elapsedRealtime()))

    fun pttAbort() = finishPtt(ptt.abort())

    fun pttLevel(): Float = if (ptt.active) recorder.level() else 0f

    fun voiceHint(text: String?) = _state.update { it.copy(voiceHint = text) }

    private fun finishPtt(a: PttAction) {
        when (a) {
            PttAction.Send -> {
                val f = recorder.stop()
                if (f == null) voiceHint(str(R.string.ui_orb_idle)) else { pttSentAt = SystemClock.elapsedRealtime(); uploadMemo(f) }
            }
            is PttAction.Discard -> {
                recorder.cancel()
                a.hint?.let(::voiceHint)
            }
            else -> Unit
        }
        syncPtt()
    }

    private fun syncPtt() = _state.update { it.copy(ptt = ptt.phase, pttStartedAt = ptt.startedAt) }

    // ---- shortcuts / tile / widgets ----

    fun launch(l: Launch) = _state.update { it.copy(launch = l) }

    fun goTo(name: String) = _state.update { it.copy(goTo = name) }

    private val accounts = app.getSharedPreferences("account_seq", android.content.Context.MODE_PRIVATE)

    /** Counts up with every other person: the screens are built anew then, with nothing typed or open from the last one. */
    var account by mutableIntStateOf(accounts.getInt("n", 0))
        private set

    /** Kept here so a turned phone does not lose the open text box, the draft or the answer. */
    var talk: io.github.jarvis.companion.ui.front.JarvisTalk? = null

    fun wentTo() = _state.update { it.copy(goTo = null) }

    fun launched() = _state.update { it.copy(launch = null) }

    /** Opens the chat with `text` in the composer (not sent). */
    fun prefill(text: String) = _state.update { it.copy(draft = text, launch = Launch.CHAT) }

    /** Opens the chat and sends `text` right away (no tap on Send). */
    fun sendInChat(text: String) {
        _state.update { it.copy(launch = Launch.CHAT) }
        send(text)
    }

    fun draftUsed() = _state.update { it.copy(draft = null) }

    /** Last message from the other instance (`GET /messages/latest`) for the Now strip; null when none or unreachable. */
    suspend fun latestMessage(): io.github.jarvis.companion.widget.LatestMessage? {
        val a = api ?: return null
        return runCatching { io.github.jarvis.companion.widget.MessageLogic.parse(a.rawFeed("/messages/latest")) }.getOrNull()
    }

    // ---- file viewer ----

    /** Opens a server file in the viewer (images, PDFs, text) or hands it to another app. */
    fun openFile(url: String, name: String, mime: String? = null, cookie: String? = null, libraryId: String? = null, moneyEntry: String? = null, contractDoc: Int? = null) {
        val a = api ?: return setError(str(R.string.vm_not_paired))
        val ctx = getApplication<Application>()
        val kind = FileKinds.kind(name, mime)
        _state.update { it.copy(viewer = ViewerState(name, kind, mime)) }
        viewModelScope.launch {
            try {
                val f = if (contractDoc != null) FileCache.getContractDoc(ctx, a, contractDoc, name) else if (moneyEntry != null) FileCache.getMoneyReceipt(ctx, a, moneyEntry, name) else if (libraryId != null) FileCache.getLibrary(ctx, a, libraryId, FileKinds.safe(name)) else FileCache.get(ctx, a, fileUrl(url), FileKinds.safe(name), cookie)
                if (kind == FileKind.OTHER) {
                    _state.update { it.copy(viewer = null) }
                    FileCache.openExternally(ctx, f, name, mime)
                } else {
                    _state.update { s -> s.copy(viewer = s.viewer?.takeIf { it.name == name }?.copy(file = f)) }
                }
            } catch (e: Exception) {
                _state.update { s -> s.copy(viewer = s.viewer?.copy(error = e.message ?: "$e")) }
            }
        }
    }

    /** Opens a receipt of an expense in the file viewer. */
    fun openMoneyReceipt(entryId: String, r: MoneyReceipt) {
        if (!io.github.jarvis.companion.data.ReceiptCardLogic.isCardName(r.name)) return openFile("", r.name, r.mime, moneyEntry = entryId)
        val a = api ?: return setError(str(R.string.vm_not_paired))
        viewModelScope.launch {
            val card = try {
                io.github.jarvis.companion.data.ReceiptCardLogic.parse(FileCache.getMoneyReceipt(getApplication(), a, entryId, r.name).readText())
            } catch (e: Exception) {
                null
            }
            if (card != null) _state.update { it.copy(receiptCard = card) } else openFile("", r.name, r.mime, moneyEntry = entryId)
        }
    }

    fun closeReceiptCard() = _state.update { it.copy(receiptCard = null) }

    /** Opens a contract's shared document in the file viewer. */
    fun openContractDoc(id: Int, d: io.github.jarvis.companion.data.ContractDoc) = openFile("", d.name, d.mime, contractDoc = id)

    fun closeViewer() = _state.update { it.copy(viewer = null) }

    fun saveViewed() {
        val v = _state.value.viewer ?: return
        val f = v.file ?: return
        viewModelScope.launch {
            try {
                Downloads.save(getApplication(), f, v.name, v.mime)
                android.widget.Toast.makeText(getApplication(), str(R.string.vm_saved_dl), android.widget.Toast.LENGTH_SHORT).show() // the viewer covers the snackbar
            } catch (e: Exception) {
                android.widget.Toast.makeText(getApplication(), str(R.string.vm_save_failed, e.message ?: e), android.widget.Toast.LENGTH_LONG).show()
            }
        }
    }

    // ---- location ----

    /** Pauses/resumes locally (service) and on the server; the local switch applies even when offline. */
    fun setLocationPaused(paused: Boolean) {
        val ctx = getApplication<Application>()
        LocationSettings.get(ctx).setPaused(paused)
        LocationController.apply(ctx)
        val a = api ?: return
        viewModelScope.launch {
            try {
                if (paused) a.pauseLocation() else a.resumeLocation()
            } catch (e: Exception) {
                setError(str(R.string.vm_server_not_updated, e.message ?: "$e"))
            }
        }
    }

    fun saveHome(lat: Double, lon: Double) {
        val a = api ?: return setError(str(R.string.vm_not_paired))
        val ctx = getApplication<Application>()
        viewModelScope.launch {
            try {
                setError(a.saveZone("home", lat, lon))
                Uploader.refreshZones(ctx)
            } catch (e: Exception) {
                handleError(e)
            }
        }
    }

    fun refreshZones() = viewModelScope.launch { Uploader.refreshZones(getApplication()) }

    /** Absolute one-time dashboard login URL that lands on `next`; throws on API errors. */
    suspend fun dashboardLoginUrl(next: String): String {
        val a = api ?: throw ApiException(401, "Not paired")
        val base = _state.value.serverUrl ?: throw ApiException(401, "Not paired")
        return DashboardLinks.loginUrl(base, a.dashboardSession(), next)
    }

    fun fileUrl(path: String): String = api?.resolve(path) ?: path

    fun finishOnboarding() = _state.update { it.copy(onboarding = false) }

    fun dismissError() = _state.update { it.copy(error = null) }

    // ---- events ----

    private fun connectEvents() {
        val a = api ?: return
        if (!active || source != null) return
        reconnect?.cancel()
        source = a.events(lastEventId, listener)
    }

    private fun stopEvents() {
        reconnect?.cancel()
        source?.cancel()
        source = null
        _state.update { it.copy(connected = false, typing = false) }
    }

    private fun scheduleReconnect() {
        if (!active || api == null) return
        reconnect?.cancel()
        reconnect = viewModelScope.launch {
            delay(backoffMs)
            backoffMs = (backoffMs * 2).coerceAtMost(30_000)
            if (lastEventId == null) loadLatest() else connectEvents()
        }
    }

    private val listener = object : EventSourceListener() {
        override fun onOpen(eventSource: EventSource, response: Response) {
            backoffMs = 1_000
            _state.update { it.copy(connected = true, error = null) }
            synced()
            offline.flush()
            kitchen.live.onConnected()
            io.github.jarvis.companion.connections.CommandRunner.catchUp(getApplication())
            refreshJobs()
        }

        override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
            id?.toLongOrNull()?.let { lastEventId = it }
            synced()
            if (type == "command") io.github.jarvis.companion.connections.CommandRunner.onEvent(getApplication(), data)
            if (type == "app_update") update.check(force = true)
            val json = runCatching { JSONObject(data) }.getOrNull() ?: return
            when (type) {
                "message.created", "message.edited" -> parseMessage(json).let { m ->
                    upsert(m)
                    if (!m.isUser) inbox.refreshSoon()
                    maybeAutoPlay(m)
                    if (type == "message.created") maybeAutoOpen(m)
                    m.notice.live?.let { io.github.jarvis.companion.data.LiveStore.update(getApplication(), it) }
                    if (type == "message.created") io.github.jarvis.companion.device.DeviceActionRunner.onMessage(getApplication(), m)
                }
                "message.deleted" -> _state.update { s -> s.copy(messages = s.messages.filterNot { it.id == json.optString("id") }) }
                "typing" -> _state.update { it.copy(typing = json.optBoolean("active")) }
                "job.updated", "job.finished" -> onJobEvent(json)
                "data.changed" -> kitchen.live.onChanged(json)
                "reset" -> viewModelScope.launch {
                    eventSource.cancel()
                    source = null
                    lastEventId = null
                    loadLatest()
                }
            }
        }

        override fun onClosed(eventSource: EventSource) = dropped(eventSource, null)

        override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
            val code = response?.code
            if (code == 401 || code == 403) {
                handleError(ApiException(code, "Device not authorized; pair again"))
                if (source === eventSource) source = null
                _state.update { it.copy(connected = false) }
                return
            }
            dropped(eventSource, t)
        }

        private fun dropped(eventSource: EventSource, t: Throwable?) {
            if (source !== eventSource) return
            source = null
            _state.update { it.copy(connected = false, typing = false) }
            viewModelScope.launch { scheduleReconnect() }
        }
    }

    // ---- helpers ----

    /** Elapsed-realtime of the last push-to-talk memo sent, until its spoken reply has been auto-played. */
    private var pttSentAt: Long? = null
    private val autoPlayed = HashSet<String>()

    fun audioUrl(path: String): String = api?.resolve(path) ?: path

    /** A spoken reply to a just-sent push-to-talk request plays once, if the app is open and the setting is on. */
    private fun maybeAutoPlay(m: Message) {
        val url = m.audioUrl ?: return
        if (m.isUser) return
        val ctx: Application = getApplication()
        val play = AutoPlay.shouldPlay(
            enabled = SpokenSettings.get(ctx).autoPlay.value,
            appVisible = AppVisibility.appVisible,
            pttSentAt = pttSentAt,
            now = SystemClock.elapsedRealtime(),
            alreadyPlayed = m.id in autoPlayed,
            driving = io.github.jarvis.companion.car.DriveMode.on && io.github.jarvis.companion.car.DriveMode.screen,
        )
        if (!play) return
        autoPlayed += m.id
        pttSentAt = null
        SpeechPlayer.play(ctx, m.id, audioUrl(url))
    }

    private val autoOpened = HashSet<String>()

    /** A file asked for in the chat (`auto_open`): opens in the default app, or asks first above the size limit. */
    private fun maybeAutoOpen(m: Message) {
        if (m.isUser || !autoOpened.add(m.id)) return
        val f = m.files.firstOrNull { it.autoOpen && it.url != null } ?: return
        when (FileKinds.autoOpen(true, f.size, f.autoOpenMaxMb)) {
            AutoOpen.OPEN -> openAuto(f)
            AutoOpen.ASK -> _state.update { it.copy(askFile = f) }
            AutoOpen.NONE -> Unit
        }
    }

    /** Downloads the file (FileCache) and opens it with ACTION_VIEW in the default app. */
    fun openAuto(f: FileRef) {
        _state.update { it.copy(askFile = null) }
        val a = api ?: return
        val url = f.url ?: return
        val ctx = getApplication<Application>()
        viewModelScope.launch {
            try {
                val file = FileCache.get(ctx, a, fileUrl(url), FileKinds.safe(f.name))
                FileCache.openExternally(ctx, file, f.name, null, chooser = false)
            } catch (e: Exception) {
                setError(e.message ?: "$e")
            }
        }
    }

    fun dismissAskFile() = _state.update { it.copy(askFile = null) }

    private fun upsert(m: Message) = _state.update { s -> s.copy(messages = merge(s.messages, listOf(m))) }

    private fun merge(current: List<Message>, incoming: List<Message>): List<Message> {
        val byId = LinkedHashMap<String, Message>()
        current.forEach { byId[it.id] = it }
        for (m in incoming) {
            m.clientMsgId?.let { cid -> byId.remove("local:$cid") }
            byId[m.id] = m
        }
        return byId.values.sortedBy { it.order }
    }

    /** Health ping for the "server not reachable" banner; false when unpaired or the server does not answer. */
    suspend fun pingServer(): Boolean = api?.healthz() ?: false

    /** Retry button: reconnect the live link now instead of waiting for the backoff. */
    fun retryConnection() {
        if (!active || api == null) return
        backoffMs = 1_000
        reconnect?.cancel()
        if (source == null) { if (lastEventId == null) loadLatest() else connectEvents() }
        offline.flush()
    }

    private fun synced() = _state.update { it.copy(lastSync = System.currentTimeMillis()) }

    /** A button answered 409 (already done, maybe from another channel) or 410 (expired): a clear line. */
    private fun actionError(e: Exception): Exception = when {
        e is ApiException && e.code == 409 -> Exception(str(R.string.ui_action_used))
        e is ApiException && e.code == 410 -> Exception(str(R.string.ui_action_expired))
        else -> e
    }

    private fun str(id: Int, vararg a: Any): String = AppLocale.wrap(getApplication()).getString(id, *a)

    private fun setError(msg: String) = _state.update { it.copy(error = msg) }

    private fun handleError(e: Exception) {
        val msg = when {
            e is ApiException && e.code == 401 -> str(R.string.vm_unauth)
            e is ApiException && e.code == 503 -> str(R.string.vm_starting)
            e is ApiException && e.code == 429 -> str(R.string.vm_rate)
            else -> e.message ?: e.toString()
        }
        setError(msg)
    }

    override fun onCleared() {
        offline.close()
        money.stopWatchingNetwork()
        stopEvents()
        ptt.abort()
        recorder.cancel()
    }

    private companion object {
        const val DEFAULT_UPLOAD_CAP = 20L * 1024 * 1024
        const val STATUS_CACHE = "status"
        const val CHAT_CACHE = "chat/history"
    }
}

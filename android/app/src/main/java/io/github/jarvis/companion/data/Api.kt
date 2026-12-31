package io.github.jarvis.companion.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import okhttp3.sse.EventSources
import io.github.jarvis.companion.location.Zone
import io.github.jarvis.companion.share.StagedFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

class ApiException(val code: Int, message: String) : IOException(message)

/** Thin client for the server's `/api/v1` (see docs/app-api.md). */
class Api(private val baseUrl: String, private val token: String?) : PlugsApi {

    private fun url(path: String) = baseUrl.trimEnd('/') + "/api/v1" + path

    private fun request(path: String) = Request.Builder().url(url(path)).apply {
        token?.let { header("Authorization", "Bearer $it") }
        // the admin's Instances page lists the phone app versions (counts only)
        if (appVersion.isNotBlank()) header("X-App-Version", appVersion)
    }

    private suspend fun callText(req: Request): String = withContext(Dispatchers.IO) {
        http.newCall(req).execute().use { r ->
            val body = r.body.string()
            if (!r.isSuccessful) {
                val detail = runCatching { JSONObject(body).optString("detail") }.getOrNull()
                throw ApiException(r.code, detail?.ifEmpty { null } ?: "HTTP ${r.code}")
            }
            body
        }
    }

    private suspend fun call(req: Request): JSONObject {
        val body = callText(req)
        return if (body.isBlank()) JSONObject() else JSONObject(body)
    }

    private fun post(path: String, json: JSONObject) =
        request(path).post(json.toString().toRequestBody(JSON)).build()

    /** Unauthenticated liveness probe (`/healthz`, outside `/api/v1`); throws [ApiException] unless 2xx. */
    suspend fun serverHealthz() {
        callText(Request.Builder().url(baseUrl.trimEnd('/') + "/healthz").build())
    }

    /** Authenticated reachability check with this token (`/status`). */
    suspend fun serverAuthCheck() {
        statusJson()
    }

    suspend fun pair(code: String, deviceName: String): Paired =
        call(post("/pair", JSONObject().put("code", code).put("device_name", deviceName))).let { Paired(it.getString("token"), it.optString("user")) }

    /** [user]: the person's id on that server ("" when it does not say). */
    data class Paired(val token: String, val user: String)

    /** Newest APK the server holds, or null when there is none. */
    suspend fun appUpdate(): io.github.jarvis.companion.update.UpdateInfo? =
        io.github.jarvis.companion.update.UpdateLogic.parse(call(request("/app/update").build()))

    /** The page where a phone without the app gets it, with a fresh one-time code (`/app/download-code`). */
    suspend fun appDownloadLink(): String = call(post("/app/download-code", JSONObject())).let {
        io.github.jarvis.companion.update.UpdateLogic.downloadLink(baseUrl, it.getString("path"), it.getString("code"))
    }

    /** Streams `/app/apk` into [dest]; returns its sha256 (hex). [progress] gets 0..1. */
    suspend fun downloadApk(dest: java.io.File, progress: (Float) -> Unit): String = withContext(Dispatchers.IO) {
        downloadHttp.newCall(request("/app/apk").build()).execute().use { r ->
            if (!r.isSuccessful) throw ApiException(r.code, "HTTP ${r.code}")
            val total = r.body.contentLength()
            val md = java.security.MessageDigest.getInstance("SHA-256")
            var done = 0L
            r.body.byteStream().use { input ->
                dest.outputStream().use { out ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        out.write(buf, 0, n)
                        md.update(buf, 0, n)
                        done += n
                        if (total > 0) progress(done.toFloat() / total)
                    }
                }
            }
            io.github.jarvis.companion.update.UpdateLogic.hex(md)
        }
    }

    suspend fun status(): Status = parseStatus(statusJson())

    /** Unauthenticated `GET /healthz` at the server root with a short timeout: true when the process answers. */
    suspend fun healthz(): Boolean = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder().url(baseUrl.trimEnd('/') + "/healthz").build()
            pingHttp.newCall(req).execute().use { it.isSuccessful }
        } catch (e: IOException) {
            false
        }
    }

    /** The raw `/status` answer (the app caches it so feature pages stay reachable offline). */
    suspend fun statusJson(): JSONObject = call(request("/status").build())

    /** [replyTo]: id of a message to answer (a sub-agent's question or result goes to that task). */
    /** [at] = epoch seconds when it was typed, for a message that waited: "tomorrow" counts from then. */
    suspend fun chat(text: String, clientMsgId: String, replyTo: String? = null, at: Long? = null): Message =
        parseMessage(
            call(post("/chat", JSONObject().put("text", text).put("client_msg_id", clientMsgId).apply { replyTo?.let { put("reply_to", it) }; at?.let { put("at", it) } }))
                .getJSONObject("message"),
        )

    /** Stop button: cancels the chat turn running now (`POST /chat/stop`). */
    suspend fun chatStop() {
        call(post("/chat/stop", JSONObject()))
    }

    /** [clientId]: a retry with the same id files nothing twice; [at] = epoch seconds when it was written. */
    suspend fun capture(text: String, clientId: String, at: Long): io.github.jarvis.companion.capture.CaptureResult =
        io.github.jarvis.companion.capture.CaptureLogic.parse(call(post("/capture", JSONObject().put("text", text).put("client_id", clientId).put("at", at))))

    suspend fun undoCapture(token: String) {
        call(post("/capture/undo", JSONObject().put("undo_token", token)))
    }

    /** Everything waiting for a decision (`GET /inbox`). */
    suspend fun inbox(): List<InboxItem> = inboxAll().items

    /** The inbox with its snoozed items (`GET /inbox`). */
    suspend fun inboxAll(): InboxData = InboxLogic.parseAll(call(request("/inbox").build()))

    /** Hides an item until [whenValue]: later_today | tomorrow | next_week | YYYY-MM-DD (`POST /inbox/snooze`). */
    suspend fun inboxSnooze(id: String, whenValue: String) {
        call(post("/inbox/snooze", JSONObject().put("id", id).put("when", whenValue)))
    }

    /** Hides an item until its content changes (`POST /inbox/dismiss`). */
    suspend fun inboxDismiss(id: String) {
        call(post("/inbox/dismiss", JSONObject().put("id", id)))
    }

    /** Dismisses every information item, never an ask (`POST /inbox/clear` {scope: info}); returns the dismissed ids. */
    suspend fun inboxClearInfo(): List<String> = InboxLogic.clearedIds(call(post("/inbox/clear", InboxLogic.clearBody())))

    /** Brings several dismissed items back (`POST /inbox/restore` {ids}): the Undo of "Clear info". */
    suspend fun inboxRestoreAll(ids: List<String>) {
        call(post("/inbox/restore", JSONObject().put("ids", org.json.JSONArray(ids))))
    }

    /** Undoes a snooze or dismiss (`POST /inbox/restore`). */
    suspend fun inboxRestore(id: String) {
        call(post("/inbox/restore", JSONObject().put("id", id)))
    }

    /** Answers an item inline (`POST /inbox/<id>/answer`); the same [clientId] on a retry answers `duplicate: true`. */
    suspend fun inboxAnswer(id: String, body: JSONObject): JSONObject =
        call(post("/inbox/" + java.net.URLEncoder.encode(id, "UTF-8").replace("+", "%20") + "/answer", body))

    /** Marks an unread digest as read (`POST /inbox/read`). */
    suspend fun inboxRead(id: String) {
        call(post("/inbox/read", JSONObject().put("id", id)))
    }

    /** `DELETE /messages/{id}`: removes one chat message on every device; repeating it is harmless. */
    suspend fun chatDelete(messageId: String) {
        call(request("/messages/${enc(messageId)}").delete().build())
    }

    /** Thumbs on a reply: [rating] 1, -1 or 0 (clear). */
    suspend fun chatFeedback(messageId: String, rating: Int, note: String? = null) {
        call(post("/chat/feedback", JSONObject().put("message_id", messageId).put("rating", rating).apply { if (!note.isNullOrBlank()) put("note", note) }))
    }

    /** The usual amount for a category ("Add 23.40 € groceries?"): cents or null without history. */
    suspend fun moneySuggest(category: String): Pair<Long?, String> =
        call(request("/money/suggest?category=" + java.net.URLEncoder.encode(category, "UTF-8")).build()).let { o ->
            (if (o.isNull("amount_cents")) null else o.optLong("amount_cents")) to o.optString("currency", "EUR")
        }

    suspend fun action(messageId: String, actionId: String) {
        call(post("/actions", JSONObject().put("message_id", messageId).put("action_id", actionId)))
    }

    /** Returns history (oldest first) and the event id to resume `/events` from. */
    suspend fun messages(before: String? = null, limit: Int = 50): Pair<List<Message>, Long> = parseMessagesPage(messagesRaw(before, limit))

    /** The same page as raw JSON text (the app keeps the latest page for offline reading). */
    suspend fun messagesRaw(before: String? = null, limit: Int = 50): String {
        val q = "?limit=$limit" + (before?.let { "&before=$it" } ?: "")
        return callText(request("/messages$q").build())
    }

    fun parseMessagesPage(raw: String): Pair<List<Message>, Long> {
        val o = JSONObject(raw)
        val arr = o.getJSONArray("messages")
        return (0 until arr.length()).map { parseMessage(arr.getJSONObject(it)) } to o.optLong("last_event_id", 0)
    }

    fun events(lastEventId: Long?, listener: EventSourceListener): EventSource {
        val req = request("/events").header("Accept", "text/event-stream").apply {
            lastEventId?.let { header("Last-Event-ID", it.toString()) }
        }.build()
        return EventSources.createFactory(sseHttp).newEventSource(req, listener)
    }

    /**
     * Files (one chat message, `POST /upload`) with an optional text. Same `clientMsgId` on a retry → the
     * server returns the stored message instead of sending it twice.
     */
    suspend fun upload(
        files: List<StagedFile>,
        text: String,
        clientMsgId: String,
        onProgress: (sent: Long, total: Long) -> Unit = { _, _ -> },
    ): Message {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM).apply {
            if (text.isNotBlank()) addFormDataPart("text", text)
            addFormDataPart("client_msg_id", clientMsgId)
            files.forEach { f -> addFormDataPart("file", f.name, f.file.asRequestBody(f.mime.toMediaTypeOrNull())) }
        }.build()
        val req = request("/upload").post(ProgressBody(form, onProgress)).build()
        val body = withContext(Dispatchers.IO) {
            uploadHttp.newCall(req).execute().use { r ->
                val b = r.body.string()
                if (!r.isSuccessful) {
                    val detail = runCatching { JSONObject(b).optString("detail") }.getOrNull()
                    throw ApiException(r.code, detail?.ifEmpty { null } ?: "HTTP ${r.code}")
                }
                b
            }
        }
        return parseMessage(JSONObject(body).getJSONObject("message"))
    }

    /** Compact data for the home-screen widgets (`GET /widgets`, cached 5 min on the server). */
    suspend fun today(refresh: Boolean = false): TodayData =
        parseToday(call(request("/today" + if (refresh) "?refresh=1" else "").build()))

    /** Raw JSON for the widgets that keep their own copy (shopping, today, home). */
    suspend fun rawShopping(): String = callText(request("/kitchen/shopping").build())

    suspend fun rawShoppingAction(body: JSONObject): String = callText(post("/kitchen/shopping", body))

    suspend fun rawToday(refresh: Boolean = false): String = callText(request("/today" + if (refresh) "?refresh=1" else "").build())

    /** Raw JSON of a small read-only feed (`/commute`, `/messages/latest`, `/car/parking`, `/briefing/today`, `/jobs`). */
    // ---- briefing (brief2: Today hero, section prefs, "for tomorrow", wake event) ----

    suspend fun briefingRaw(refresh: Boolean = false): String =
        callText(request("/briefing/today" + if (refresh) "?refresh=1" else "").build())

    suspend fun briefingSwitches(): String = callText(request("/briefing/prefs").build())

    suspend fun briefingSetSwitch(key: String, on: Boolean) {
        call(request("/briefing/prefs").put(JSONObject().put("sections", JSONObject().put(key, on)).toString().toRequestBody(JSON)).build())
    }

    /** The `text` of `GET /briefing/spoken`; "" before today's brief. */
    suspend fun briefingSpoken(): String = JSONObject(callText(request("/briefing/spoken").build())).optString("text")

    suspend fun briefing(refresh: Boolean = false): BriefHero =
        BriefLogic.parse(callText(request("/briefing/today" + if (refresh) "?refresh=1" else "").build()))

    suspend fun briefingSetPrefs(prefs: Map<String, String>) {
        call(request("/briefing/prefs").put(JSONObject().put("prefs", JSONObject(prefs)).toString().toRequestBody(JSON)).build())
    }

    /** Tells the server the app's language so notification texts match (`POST /app/settings`). */
    suspend fun setAppLanguage(language: String) {
        call(post("/app/settings", JSONObject().put("language", language)))
    }

    /** Quiet window and digest times in effect on the server (`GET /app/notifications`). */
    suspend fun notificationPrefs(): QuietPrefs = QuietLogic.parse(call(request("/app/notifications").build()))

    suspend fun setNotificationPrefs(p: QuietPrefs): QuietPrefs =
        QuietLogic.parse(call(post("/app/notifications", QuietLogic.body(p))))

    /** Admin only: counts-only status of every instance (`GET /admin/instances`). */
    suspend fun adminInstances(): ServerOverview = ServerLogic.parse(call(request("/admin/instances").build()))

    /** Admin only: restart an instance; returns the server's status line. */
    suspend fun restartInstance(name: String): String =
        call(post("/admin/instances/" + java.net.URLEncoder.encode(name, "UTF-8") + "/restart", JSONObject())).optString("status")

    /** Admin only (R09): Claude login status and a running login (`GET /admin/claude`). */
    suspend fun claudeLogin(): ClaudeLogin = ClaudeLoginLogic.parse(call(request("/admin/claude").build()))

    suspend fun claudeCheck(): ClaudeLogin = ClaudeLoginLogic.parse(call(post("/admin/claude/check", JSONObject())))

    /** Starts the URL + code login on the server; the answer carries the sign-in URL. */
    suspend fun claudeLoginStart(): ClaudeLogin = ClaudeLoginLogic.parse(call(post("/admin/claude/login", JSONObject())))

    suspend fun claudeLoginCode(code: String): ClaudeLogin =
        ClaudeLoginLogic.parse(call(post("/admin/claude/login/code", JSONObject().put("code", code))))

    suspend fun claudeLoginCancel(): ClaudeLogin = ClaudeLoginLogic.parse(call(post("/admin/claude/login/cancel", JSONObject())))

    /** A token from `claude setup-token`; stored on the server, never sent back. */
    suspend fun claudeToken(token: String): ClaudeLogin =
        ClaudeLoginLogic.parse(call(post("/admin/claude/token", JSONObject().put("token", token))))

    /** User role: asks the admin for help (`POST /help-request`); the server adds the status note. */
    suspend fun helpRequest(topic: String, text: String) {
        call(post("/help-request", HelpRequest.body(topic, text)))
    }

    suspend fun briefingTomorrow(text: String) {
        call(post("/briefing/tomorrow", JSONObject().put("text", text)))
    }

    suspend fun briefingOpened(section: String) {
        call(post("/briefing/opened", JSONObject().put("section", section)))
    }

    /** Only the reason leaves the phone ("woke at" = now). Returns the server's `why` (delivered, outside_window, …). */
    suspend fun briefingWake(reason: String): String =
        call(post("/briefing/wake", JSONObject().put("reason", reason))).optString("why")

    suspend fun rawFeed(path: String): String = callText(request(path).build())

    /** A small JSON call ([method] GET, POST, PATCH or DELETE) for the tool sheets (todos, messages). */
    suspend fun json(method: String, path: String, body: JSONObject? = null): JSONObject {
        val payload = (body ?: JSONObject()).toString().toRequestBody(JSON)
        val b = request(path)
        val req = when (method) {
            "GET" -> b.get()
            "POST" -> b.post(payload)
            "PATCH" -> b.patch(payload)
            "DELETE" -> b.delete()
            else -> throw IllegalArgumentException(method)
        }.build()
        return call(req)
    }

    suspend fun rawHome(refresh: Boolean = false): String = callText(request("/home" + if (refresh) "?refresh=1" else "").build())

    suspend fun widgets(refresh: Boolean = false): String = callText(request("/widgets" + if (refresh) "?refresh=1" else "").build())

    /** Downloads a server file (signed URL or a dashboard link with its cookie) into `dest`. */
    suspend fun download(url: String, dest: java.io.File, cookie: String? = null) = withContext(Dispatchers.IO) {
        val req = Request.Builder().url(url).apply { cookie?.let { header("Cookie", it) } }.build()
        uploadHttp.newCall(req).execute().use { r ->
            if (!r.isSuccessful) throw ApiException(r.code, if (r.code == 403) "Link expired, reopen the chat" else "HTTP ${r.code}")
            val tmp = java.io.File(dest.path + ".part")
            r.body.byteStream().use { inp -> tmp.outputStream().use { inp.copyTo(it) } }
            if (!tmp.renameTo(dest)) throw IOException("Can't save ${dest.name}")
        }
    }

    /** One OwnTracks JSON message (`location` / `transition`); the server answers `[]`. */
    suspend fun postLocation(json: String) {
        callText(request("/location").post(json.toRequestBody(JSON)).build())
    }

    /** Car Bluetooth connect/disconnect (+ one fix on disconnect) for the parking spot. */
    suspend fun postCarEvent(kind: String, ts: Long, lat: Double?, lon: Double?, acc: Float?) {
        val body = JSONObject().put("kind", kind).put("ts", ts)
        if (lat != null && lon != null) body.put("lat", lat).put("lon", lon)
        if (acc != null) body.put("accuracy", acc.toDouble())
        call(post("/car/event", body))
    }

    /** Tells the server the car is connected (driving mode: short answers, non-urgent notices wait). */
    suspend fun postDriving(on: Boolean) {
        call(post("/context/driving", JSONObject().put("on", on)))
    }

    /** Health Connect summaries/sessions/HR/SpO2 (POST /health, idempotent per date/timestamp). */
    suspend fun postHealth(body: JSONObject) {
        call(post("/health", body))
    }

    /** Saved places (zones) and whether location is paused on the server. */
    suspend fun zones(): Pair<List<Zone>, Boolean> {
        val o = call(request("/zones").build())
        val arr = o.getJSONArray("zones")
        val zones = (0 until arr.length()).map { i ->
            val z = arr.getJSONObject(i)
            Zone(z.getString("name"), z.getDouble("lat"), z.getDouble("lon"), z.optDouble("radius_m", 100.0))
        }
        return zones to o.optBoolean("paused")
    }

    /** Saves a place directly (the user confirmed in the app). Returns the server's confirmation text. */
    suspend fun saveZone(name: String, lat: Double, lon: Double, radiusM: Double? = null): String {
        val body = JSONObject().put("name", name).put("lat", lat).put("lon", lon)
        radiusM?.let { body.put("radius_m", it) }
        return call(post("/zones", body)).optString("text")
    }

    suspend fun pauseLocation(hours: Double? = null) {
        call(post("/location/pause", JSONObject().apply { hours?.let { put("hours", it) } }))
    }

    suspend fun resumeLocation() {
        call(post("/location/resume", JSONObject()))
    }

    // --- Workouts (`/workouts/...`, `features.workouts`) ---
    suspend fun workoutsGet(path: String): JSONObject = call(request("/workouts$path").build())

    suspend fun workoutsPost(path: String, body: JSONObject = JSONObject()): JSONObject = call(post("/workouts$path", body))

    suspend fun workoutsPut(path: String, body: JSONObject): JSONObject =
        call(request("/workouts$path").put(body.toString().toRequestBody(JSON)).build())

    suspend fun workoutsPatch(path: String, body: JSONObject): JSONObject =
        call(request("/workouts$path").patch(body.toString().toRequestBody(JSON)).build())

    suspend fun workoutsDelete(path: String): JSONObject = call(request("/workouts$path").delete().build())

    /** `GET /health/summary`: sleep, steps, resting HR, weight (null blocks when empty). */
    suspend fun rawHealthSummary(): String = callText(request("/health/summary").build())

    // --- Money (`/money/...`, `features.expenses`) ---
    suspend fun moneySummary(): MoneySummary = MoneyParse.summary(call(request("/money/summary").build()))

    /** `GET /money/query|breakdown|top` with [params] already URL-encoded as `k=v` pairs. */
    suspend fun moneyGet(path: String, params: Map<String, String>): JSONObject {
        val q = params.entries.joinToString("&") { (k, v) -> k + "=" + java.net.URLEncoder.encode(v, "UTF-8") }
        return call(request("/money/$path" + if (q.isEmpty()) "" else "?$q").build())
    }

    suspend fun moneyEntries(before: String): JSONObject = call(request("/money/entries?limit=100&before=$before").build())

    /** `POST /money/entries`; idempotent by [uuid]. */
    suspend fun moneyAdd(body: JSONObject): JSONObject = call(post("/money/entries", body))

    /** `PATCH /money/entries/{id}` with only the changed fields; idempotent. */
    suspend fun moneyPatch(id: String, body: JSONObject): JSONObject =
        call(request("/money/entries/$id").patch(body.toString().toRequestBody(JSON)).build())

    /** `DELETE /money/entries/{id}`: soft delete, undoable; repeating it is a no-op. */
    suspend fun moneyDelete(id: String): JSONObject = call(request("/money/entries/$id").delete().build())

    /** `POST /money/entries/{id}/undo`: reverts the entry's latest step. */
    suspend fun moneyUndo(id: String): JSONObject = call(post("/money/entries/$id/undo", JSONObject()))

    suspend fun moneySettle(body: JSONObject): JSONObject = call(post("/money/settle", body))

    // --- Contracts and subscriptions (`/contracts...`, `features.contracts`) ---
    suspend fun contractAdd(body: JSONObject): JSONObject = call(post("/contracts", body))

    suspend fun contractPatch(id: Int, body: JSONObject): JSONObject =
        call(request("/contracts/$id").patch(body.toString().toRequestBody(JSON)).build())

    suspend fun contractDelete(id: Int): JSONObject = call(request("/contracts/$id").delete().build())

    /** `accept` adds the suggestion, `dismiss` hides it for good. */
    suspend fun contractSuggestion(action: String, key: String): JSONObject =
        call(post("/contracts/suggestions/$action", JSONObject().put("key", key)))

    // --- Files (`/library...`, `features.files`) ---
    suspend fun libraryList(query: String): LibPage = FilesLogic.parsePage(call(request("/library?$query").build()))

    suspend fun librarySearch(q: String, limit: Int = 30): LibPage = FilesLogic.parsePage(call(request("/library/search?q=${enc(q)}&limit=$limit").build()))

    suspend fun libraryFacets(): LibFacets = FilesLogic.parseFacets(call(request("/library/facets").build()))

    suspend fun libraryRecents(limit: Int = 20): List<LibItem> = FilesLogic.items(call(request("/library/recents?limit=$limit").build()).optJSONArray("items"))

    suspend fun libraryAttention(): List<LibItem> = FilesLogic.items(call(request("/library/attention").build()).optJSONArray("items"))

    suspend fun libraryStorage(): LibStorage = FilesLogic.parseStorage(call(request("/library/storage").build()))

    suspend fun libraryTrash(): List<LibTrashItem> = FilesLogic.parseTrash(call(request("/library/trash").build()))

    suspend fun librarySeen(id: String) { call(post("/library/$id/seen", JSONObject())) }

    suspend fun libraryPatch(id: String, body: JSONObject): JSONObject = call(request("/library/$id").patch(body.toString().toRequestBody(JSON)).build())

    suspend fun libraryDelete(id: String): JSONObject = call(request("/library/$id").delete().build())

    suspend fun libraryRestore(id: String): JSONObject = call(post("/library/$id/restore", JSONObject()))

    suspend fun libraryEmptyTrash(): JSONObject = call(post("/library/trash/empty", JSONObject()))

    suspend fun libraryAsk(id: String, text: String? = null): JSONObject =
        call(post("/library/$id/ask", JSONObject().apply { if (!text.isNullOrBlank()) put("text", text) }))

    /** JPEG bytes of a thumbnail, or null when the server has none (404): the screen shows a type icon. */
    suspend fun libraryThumbnail(id: String): ByteArray? = withContext(Dispatchers.IO) {
        http.newCall(request("/library/$id/thumbnail").build()).execute().use { r ->
            if (r.code == 404) null else if (!r.isSuccessful) throw ApiException(r.code, "HTTP ${r.code}") else r.body.bytes()
        }
    }

    /** Streams the library file (inline download, marks it seen) into [dest]. */
    suspend fun libraryDownload(id: String, dest: java.io.File) = authedDownload("/library/$id/download", dest)

    /** A receipt of an expense: served from the storage shared by both partners, whoever scanned it. */
    suspend fun moneyReceiptDownload(entryId: String, name: String, dest: java.io.File) =
        authedDownload("/money/entries/${enc(entryId)}/receipts/${enc(name).replace("+", "%20")}", dest)

    /** Adds a receipt file to an expense (shared with the partner); returns the `{ok, entry}` answer. */
    suspend fun moneyReceiptUpload(entryId: String, name: String, bytes: ByteArray, mime: String?): JSONObject =
        call(request(ReceiptUpload.path(entryId, name)).post(bytes.toRequestBody((mime ?: "application/octet-stream").toMediaTypeOrNull())).build())

    /** The shared document of a contract. */
    suspend fun contractDocDownload(id: Int, dest: java.io.File) = authedDownload("/contracts/$id/doc", dest)

    private suspend fun authedDownload(path: String, dest: java.io.File) = withContext(Dispatchers.IO) {
        uploadHttp.newCall(request(path).build()).execute().use { r ->
            if (!r.isSuccessful) throw ApiException(r.code, runCatching { JSONObject(r.body.string()).optString("detail") }.getOrNull()?.ifEmpty { null } ?: "HTTP ${r.code}")
            val tmp = java.io.File(dest.path + ".part")
            r.body.byteStream().use { inp -> tmp.outputStream().use { inp.copyTo(it) } }
            if (!tmp.renameTo(dest)) throw IOException("Can't save ${dest.name}")
        }
    }

    // --- Interests (`/interests...`, `features.interests`) ---
    suspend fun interests(): InterestsData = InterestsLogic.parse(call(request("/interests").build()))

    suspend fun rawInterests(): String = callText(request("/interests").build())

    suspend fun rawInterestsForYou(): String = callText(request("/interests/for-you").build())

    suspend fun rawInterestsShared(): String = callText(request("/interests/shared").build())

    suspend fun rawLearnToday(): String = callText(request("/learn/today").build())

    suspend fun rawLearnProgress(): String = callText(request("/learn/progress").build())

    suspend fun interestsForYou(): List<ForYouItem> = InterestsLogic.forYou(call(request("/interests/for-you").build()))

    suspend fun interestWhy(id: Int): InterestWhy = InterestsLogic.why(call(request("/interests/$id/why").build()))

    suspend fun interestAdd(body: JSONObject): JSONObject = call(post("/interests", body))

    suspend fun interestPatch(id: Int, body: JSONObject): JSONObject =
        call(request("/interests/$id").patch(body.toString().toRequestBody(JSON)).build())

    suspend fun interestMute(id: Int, days: Int, clientId: String? = null): JSONObject =
        call(post("/interests/$id/mute", JSONObject().put("days", days).apply { clientId?.let { put("client_id", it) } }))

    suspend fun interestsShared(): SharedData = InterestsLogic.shared(call(request("/interests/shared").build()))

    suspend fun interestShare(id: Int): JSONObject = call(post("/interests/$id/share", JSONObject()))

    suspend fun interestUnshare(key: String): JSONObject = call(post("/interests/shared/unshare", JSONObject().put("key", key)))

    suspend fun interestSharedDismiss(key: String): JSONObject = call(post("/interests/shared/dismiss", JSONObject().put("key", key)))

    /** "Not interested" on a For you line (`POST /interests/for-you/dismiss`); [clientId] dedupes a queued retry. */
    suspend fun interestForYouDismiss(interestId: Int, title: String, clientId: String? = null): JSONObject =
        call(post("/interests/for-you/dismiss", JSONObject().put("interest_id", interestId).put("title", title).apply { clientId?.let { put("client_id", it) } }))

    suspend fun interestForget(id: Int, clientId: String? = null): JSONObject =
        call(request("/interests/$id" + (clientId?.let { "?client_id=" + java.net.URLEncoder.encode(it, "UTF-8") } ?: "")).delete().build())

    // --- Jarvis did (`/autonomy/...`, `features.autonomy`) ---

    suspend fun autonomyFeed(limit: Int = 80): DidFeed = AutonomyLogic.parseFeed(call(request("/autonomy/feed?limit=$limit").build()))

    /** `undo`, `approve` or `deny` one action; returns the new state. */
    suspend fun autonomyAct(action: String, id: String): String =
        call(post("/autonomy/$action/$id", JSONObject())).optString("state")

    suspend fun autonomyLevels(): LevelsData = AutonomyLogic.parseLevels(call(request("/autonomy/levels").build()))

    suspend fun autonomySet(body: JSONObject): LevelsData =
        AutonomyLogic.parseLevels(call(request("/autonomy/levels").put(body.toString().toRequestBody(JSON)).build()))

    // --- Kitchen (`/kitchen/...`, `features.kitchen`) ---
    suspend fun kitchenShopping(): List<ShopEntry> = KitchenParse.shopping(call(request("/kitchen/shopping").build()))

    /** `POST /kitchen/shopping` (add / check / remove / clear); returns the new open list. */
    suspend fun kitchenShoppingAction(body: JSONObject): List<ShopEntry> = KitchenParse.shopping(call(post("/kitchen/shopping", body)))

    suspend fun kitchenStock(): Pair<List<StockRow>, List<String>> =
        call(request("/kitchen/stock").build()).let { KitchenParse.stock(it) to KitchenParse.locations(it) }

    /** `POST /kitchen/stock` (add / remove / set); returns the new stock and locations. */
    suspend fun kitchenStockAction(body: JSONObject): Pair<List<StockRow>, List<String>> =
        call(post("/kitchen/stock", body)).let { KitchenParse.stock(it) to KitchenParse.locations(it) }

    suspend fun kitchenExpiring(days: Int = 3): List<StockRow> = KitchenParse.stock(call(request("/kitchen/expiring?days=$days").build()))

    /** Stock expiring within [days] and the top recipes that use it (local ranking). */
    suspend fun kitchenUseItUp(days: Int = 3): UseItUp = KitchenParse.useItUp(call(request("/kitchen/use-it-up?days=$days").build()))

    /** `GET /kitchen/fridge`: fridge stock, soonest best-before first; null on an older server (404). */
    suspend fun kitchenFridge(): List<FridgeRow>? = try {
        Fridge.rows(call(request("/kitchen/fridge").build()))
    } catch (e: ApiException) {
        if (e.code == 404) null else throw e
    }

    /** `POST /kitchen/fridge` {action: ate|used_up|thrown, id}: returns what was done (for Undo) and the new rows. */
    suspend fun kitchenFridgeAction(id: Int, action: String): Pair<JSONObject?, List<FridgeRow>> =
        call(post("/kitchen/fridge", JSONObject().put("action", action).put("id", id))).let { it.optJSONObject("done") to Fridge.rows(it) }

    /** `POST /kitchen/fridge` {action: undo, done}: puts the amount back (and drops a waste entry). */
    suspend fun kitchenFridgeUndo(done: JSONObject): List<FridgeRow> =
        Fridge.rows(call(post("/kitchen/fridge", JSONObject().put("action", "undo").put("done", done))))

    /** Receipt unit-price series of a product, or null (older server, Lidl off, never bought). */
    suspend fun kitchenPrices(name: String): PriceSeries? =
        KitchenParse.prices(call(request("/kitchen/prices?name=${java.net.URLEncoder.encode(name, "UTF-8")}").build()))

    suspend fun kitchenRecipes(): List<RecipeSummary> = KitchenParse.recipes(call(request("/kitchen/recipes").build()))

    suspend fun kitchenCookable(limit: Int = 50): List<Coverage> =
        KitchenParse.cookable(call(request("/kitchen/cookable?limit=$limit").build()))

    suspend fun kitchenRecipe(id: Int): RecipeDetail = KitchenParse.detail(call(request("/kitchen/recipes/$id").build()))

    /** `POST /kitchen/recipes/{id}/edit`: the saved recipe as a draft; saving that draft changes the recipe in place. */
    suspend fun kitchenRecipeEdit(id: Int): RecipeDraft = RecipeDraftLogic.parse(call(post("/kitchen/recipes/$id/edit", JSONObject())))

    suspend fun kitchenRecipeDelete(id: Int) {
        call(request("/kitchen/recipes/$id").delete().build())
    }

    /** JPEG bytes of a recipe's dish photo ([path] as the recipe JSON sends it), or null on 404. */
    suspend fun kitchenRecipeImage(path: String, thumb: Boolean): ByteArray? = withContext(Dispatchers.IO) {
        val p = path.removePrefix("/api/v1") + if (thumb) "&size=thumb" else ""
        http.newCall(request(p).build()).execute().use { r ->
            if (r.code == 404) null else if (!r.isSuccessful) throw ApiException(r.code, "HTTP ${r.code}") else r.body.bytes()
        }
    }

    /** `PUT /kitchen/recipes/{id}/image`: the finished-dish photo (server shrinks it and drops EXIF). */
    suspend fun kitchenRecipeImageUpload(id: Int, file: java.io.File) {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("file", "dish.jpg", file.asRequestBody("image/jpeg".toMediaTypeOrNull())).build()
        val req = request("/kitchen/recipes/$id/image").put(form).build()
        withContext(Dispatchers.IO) { uploadHttp.newCall(req).execute().use { r -> checked(r) } }
    }

    suspend fun kitchenRecipeImageDelete(id: Int) {
        call(request("/kitchen/recipes/$id/image").delete().build())
    }

    suspend fun kitchenCooked(id: Int) {
        call(post("/kitchen/recipes/$id/cooked", JSONObject()))
    }

    /** Puts the recipe's missing ingredients on the list; returns the new open list. */
    suspend fun kitchenShopMissing(id: Int): List<ShopEntry> = KitchenParse.shopping(call(post("/kitchen/recipes/$id/shop-missing", JSONObject())))

    suspend fun kitchenBarcode(code: String): BarcodeHit =
        KitchenParse.barcode(call(request("/kitchen/barcode/" + java.net.URLEncoder.encode(code, "UTF-8")).build()))

    /** `POST /kitchen/purchases`; returns the server's summary text and the barcodes it did not know. */
    suspend fun kitchenPurchases(items: List<PurchaseItem>): Pair<String, List<String>> {
        val arr = org.json.JSONArray().apply { items.forEach { put(it.json()) } }
        val o = call(post("/kitchen/purchases", JSONObject().put("items", arr)))
        val unknown = o.optJSONArray("unknown")?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty()
        return o.optString("text") to unknown
    }

    /** `POST /kitchen/stocktake/analyze`: photos (1-3) and/or text for one location; returns the proposal. */
    suspend fun kitchenStocktakeAnalyze(location: String, files: List<java.io.File>, text: String): List<StockProposal> {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM).apply {
            addFormDataPart("location", location)
            if (text.isNotBlank()) addFormDataPart("text", text)
            files.forEach { f -> addFormDataPart("file", f.name, f.asRequestBody("image/jpeg".toMediaTypeOrNull())) }
        }.build()
        val req = request("/kitchen/stocktake/analyze").post(form).build()
        val body = withContext(Dispatchers.IO) {
            uploadHttp.newCall(req).execute().use { r ->
                val b = r.body.string()
                if (!r.isSuccessful) {
                    val detail = runCatching { JSONObject(b).optString("detail") }.getOrNull()
                    throw ApiException(r.code, detail?.ifEmpty { null } ?: "HTTP ${r.code}")
                }
                b
            }
        }
        return StockTakeLogic.parse(JSONObject(body))
    }

    /** `POST /kitchen/stocktake/apply`; returns the response (summary + new stock). */
    suspend fun kitchenStocktakeApply(body: JSONObject): JSONObject = call(post("/kitchen/stocktake/apply", body))

    /** `GET /kitchen/duplicates`: products stocked in more than one place. */
    suspend fun kitchenDuplicates(): List<DuplicateRow> =
        StockTakeLogic.parseDuplicates(call(request("/kitchen/duplicates").build()))

    /** `POST /kitchen/duplicates`: keep only [keep] (a place key) or "both"; returns the remaining duplicates. */
    suspend fun kitchenDuplicatesKeep(productId: Int, keep: String): List<DuplicateRow> =
        call(post("/kitchen/duplicates", JSONObject().put("product_id", productId).put("keep", keep))).let {
            StockTakeLogic.parseDuplicates(JSONObject().put("items", it.optJSONArray("duplicates") ?: JSONArray()))
        }

    // --- Meal plan (`/kitchen/mealplan`, `features.mealplan`) ---
    suspend fun mealPlan(): MealPlanResult = MealPlanParse.result(call(request("/kitchen/mealplan").build()))

    /** `POST /kitchen/mealplan/propose`; a `hint` instead of a plan when there are too few recipes. */
    suspend fun mealPlanPropose(week: String?, regenerate: Boolean): MealPlanResult =
        MealPlanParse.result(call(post("/kitchen/mealplan/propose", JSONObject().put("regenerate", regenerate).apply { week?.let { put("week", it) } })))

    suspend fun mealPlanAccept(week: String, addMissing: Boolean): MealPlanResult =
        MealPlanParse.result(call(post("/kitchen/mealplan/accept", JSONObject().put("week", week).put("add_missing", addMissing))))

    suspend fun mealPlanAddMissing(week: String): MealPlanResult =
        MealPlanParse.result(call(post("/kitchen/mealplan/add-missing", JSONObject().put("week", week))))

    /** `POST /kitchen/mealplan/days/<date>` with `{action, ...}` (swap, recipe, swap_with, cook, kind, cooked, ask). */
    suspend fun mealPlanDay(date: String, body: JSONObject): MealPlanResult =
        MealPlanParse.result(call(post("/kitchen/mealplan/days/$date", body)))

    suspend fun mealPlanAlternatives(date: String): List<MealAlternative> =
        MealPlanParse.alternatives(call(request("/kitchen/mealplan/days/$date/alternatives").build()))

    /** `POST /kitchen/stock/move`: moves a product's stock to another place (all of it, or [qty]). */
    suspend fun kitchenStockMove(name: String, to: String, from: String? = null, qty: Double? = null): Pair<List<StockRow>, List<String>> =
        call(post("/kitchen/stock/move", JSONObject().put("name", name).put("to_location", to).apply {
            from?.let { put("from_location", it) }
            qty?.let { put("qty", it) }
        })).let { KitchenParse.stock(it) to KitchenParse.locations(it) }

    /** `POST /kitchen/recipe-drafts` with `{"url"}`, `{"text"}` or `{"manual"}`: a draft to review (may fetch a page / ask the model). */
    suspend fun recipeDraftCreate(body: JSONObject): RecipeDraft = withContext(Dispatchers.IO) {
        uploadHttp.newCall(post("/kitchen/recipe-drafts", body)).execute().use { r -> RecipeDraftLogic.parse(JSONObject(checked(r))) }
    }

    /** `POST /kitchen/recipe-drafts/photo`: 1-3 photos of a cookbook page or card (deleted on the server after reading). */
    suspend fun recipeDraftPhoto(files: List<java.io.File>): RecipeDraft {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM).apply {
            files.forEach { f -> addFormDataPart("file", f.name, f.asRequestBody("image/jpeg".toMediaTypeOrNull())) }
        }.build()
        val req = request("/kitchen/recipe-drafts/photo").post(form).build()
        return withContext(Dispatchers.IO) { uploadHttp.newCall(req).execute().use { r -> RecipeDraftLogic.parse(JSONObject(checked(r))) } }
    }

    /** `POST /kitchen/recipe-drafts/pdf`: one recipe PDF (text layer parsed locally, a scan read as images; deleted on the server). */
    suspend fun recipeDraftPdf(file: java.io.File): RecipeDraft {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("file", "recipe.pdf", file.asRequestBody("application/pdf".toMediaTypeOrNull())).build()
        val req = request("/kitchen/recipe-drafts/pdf").post(form).build()
        return withContext(Dispatchers.IO) { uploadHttp.newCall(req).execute().use { r -> RecipeDraftLogic.parse(JSONObject(checked(r))) } }
    }

    private fun checked(r: okhttp3.Response): String {
        val b = r.body.string()
        if (!r.isSuccessful) {
            val detail = runCatching { JSONObject(b).optString("detail") }.getOrNull()
            throw ApiException(r.code, detail?.ifEmpty { null } ?: "HTTP ${r.code}")
        }
        return b
    }

    suspend fun recipeDrafts(): List<DraftSummary> = RecipeDraftLogic.parseList(call(request("/kitchen/recipe-drafts").build()))

    suspend fun recipeDraft(id: String): RecipeDraft = RecipeDraftLogic.parse(call(request("/kitchen/recipe-drafts/$id").build()))

    suspend fun recipeDraftPatch(id: String, body: JSONObject): RecipeDraft =
        RecipeDraftLogic.parse(call(request("/kitchen/recipe-drafts/$id").patch(body.toString().toRequestBody(JSON)).build()))

    /** `POST …/tidy`: the model sorts a badly read recipe (ingredients among the steps); refused when something got lost. */
    suspend fun recipeDraftTidy(id: String): RecipeDraft = withContext(Dispatchers.IO) {
        uploadHttp.newCall(post("/kitchen/recipe-drafts/$id/tidy", JSONObject())).execute().use { r -> RecipeDraftLogic.parse(JSONObject(checked(r))) }
    }

    /** Save; a flagged duplicate without [update] returns ok=false and the draft (ask: update or keep both). */
    suspend fun recipeDraftSave(id: String, update: Boolean? = null): JSONObject =
        call(post("/kitchen/recipe-drafts/$id/save", JSONObject().apply { update?.let { put("update", it) } }))

    suspend fun recipeDraftDiscard(id: String) {
        call(request("/kitchen/recipe-drafts/$id").delete().build())
    }

    /** `POST /paperwork/scan`: a scanned letter (one PDF and/or page JPEGs) -> a draft to review (one model call). */
    suspend fun paperworkScan(files: List<java.io.File>, clientId: String? = null): PaperScanResult =
        PaperworkLogic.scanResult(paperworkScanRaw(files, clientId))

    /** The raw answer; a replayed [clientId] gives `{"duplicate": true}` (maybe without a draft). */
    suspend fun paperworkScanRaw(files: List<java.io.File>, clientId: String? = null): JSONObject {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM).apply {
            clientId?.let { addFormDataPart("client_id", it) }
            files.forEach { f ->
                val mime = if (f.name.lowercase().endsWith(".pdf")) "application/pdf" else if (f.name.lowercase().endsWith(".png")) "image/png" else "image/jpeg"
                addFormDataPart("file", f.name, f.asRequestBody(mime.toMediaTypeOrNull()))
            }
        }.build()
        val req = request("/paperwork/scan").post(form).build()
        return withContext(Dispatchers.IO) { uploadHttp.newCall(req).execute().use { r -> JSONObject(checked(r)) } }
    }

    suspend fun paperworkDrafts(): List<PaperDraft> = PaperworkLogic.drafts(call(request("/paperwork/drafts").build()))

    suspend fun paperworkDraftPatch(id: String, fields: PaperFields): PaperDraft =
        PaperworkLogic.draft(call(request("/paperwork/drafts/$id").patch(PaperworkLogic.fieldsJson(fields).toString().toRequestBody(JSON)).build()))

    /** Save with the last edits: the letter is filed into the library and its deadlines are reminded. */
    suspend fun paperworkSave(id: String, fields: PaperFields): PaperLetter =
        PaperworkLogic.letter(call(post("/paperwork/drafts/$id/save", JSONObject().put("fields", PaperworkLogic.fieldsJson(fields)))).getJSONObject("letter"))

    suspend fun paperworkDiscard(id: String) {
        call(request("/paperwork/drafts/$id").delete().build())
    }

    suspend fun paperworkLetters(q: String = ""): List<PaperLetter> {
        val u = url("/paperwork/letters").toHttpUrl().newBuilder().addQueryParameter("q", q).build()
        return PaperworkLogic.letters(call(request("/paperwork/letters").url(u).build()))
    }

    suspend fun paperworkDeadlines(days: Int = 60): List<PaperDeadlineItem> =
        PaperworkLogic.deadlines(call(request("/paperwork/deadlines?days=$days").build()))

    /** Undo of an auto-filed scan: the letter goes back to the confirm queue as a draft. */
    suspend fun paperworkUnfile(letterId: Int): PaperDraft =
        PaperworkLogic.draft(call(post("/paperwork/letters/$letterId/unfile", JSONObject())))

    suspend fun paperworkDone(letterId: Int) {
        call(post("/paperwork/letters/$letterId/done", JSONObject()))
    }

    /** `POST /kitchen/ingredients/parse`: the server's local line parser ("200g Mehl" → 200 g Mehl + product match). */
    suspend fun kitchenParseLines(lines: List<String>): List<DraftLine> =
        RecipeDraftLogic.parseLines(call(post("/kitchen/ingredients/parse", JSONObject().put("lines", JSONArray(lines.take(200))))))

    /** `GET /kitchen/products?q=`: the "change product" picker. */
    suspend fun kitchenProducts(q: String): List<ProductRef> =
        RecipeDraftLogic.parseProducts(call(request("/kitchen/products?limit=30&q=" + java.net.URLEncoder.encode(q, "UTF-8")).build()))

    /** Hue rooms/zones/lights/scenes (`GET /home`; refresh = ask the bridge instead of the 30 s cache). */
    suspend fun home(refresh: Boolean = false): HomeState =
        parseHome(call(request("/home" + if (refresh) "?refresh=1" else "").build()))

    /** `POST /home` (light or scene action); returns the confirmation text and the new state. */
    suspend fun homeAction(body: JSONObject): Pair<String, HomeState> {
        val o = call(post("/home", body))
        return o.optString("text") to parseHome(o.getJSONObject("home"))
    }

    /** `GET /home/rooms`: the room pictures' description as text; 404 from an older server. */
    suspend fun homeRooms(): String = callText(request("/home/rooms").build())

    /** One room picture; the names were checked by [parseRooms]. */
    suspend fun homeRoomPicture(room: String, picture: String): ByteArray = withContext(Dispatchers.IO) {
        downloadHttp.newCall(request("/home/rooms/$room/$picture").build()).execute().use { r ->
            if (!r.isSuccessful) throw ApiException(r.code, "HTTP ${r.code}")
            r.body.bytes()
        }
    }

    /** Shelly plugs (`GET /plugs`); 404 (ApiException) when the feature is off. */
    override suspend fun plugs(): List<Plug> = parsePlugs(call(request("/plugs").build()))

    /** `POST /plugs/<name>`; 409 means a critical plug needs `confirm`. */
    override suspend fun setPlug(name: String, on: Boolean, confirm: Boolean): Plug {
        val seg = java.net.URLEncoder.encode(name, "UTF-8").replace("+", "%20")
        return parsePlug(call(post("/plugs/$seg", JSONObject().put("on", on).put("confirm", confirm))))
    }

    /** `POST /plugs/all`: every non-critical plug off. */
    override suspend fun plugsAllOff(): List<Plug> = parsePlugs(call(post("/plugs/all", JSONObject().put("on", false))))

    /** Live sub-agent jobs (`GET /jobs`): active first, then finished in the last 2 h. */
    suspend fun jobs(activeOnly: Boolean = false, receivedAt: Long = 0L): List<LiveJob> =
        parseJobs(call(request("/jobs" + if (activeOnly) "?active=1" else "").build()), receivedAt)

    /** Cancels an active job (`POST /jobs/<id>/cancel`). */
    suspend fun cancelJob(id: String) {
        call(post("/jobs/$id/cancel", JSONObject()))
    }

    // --- Us (`/us/bucket*`, `/us/date/*`, `features.us`) ---
    suspend fun usBucket(): BucketState = UsParse.bucket(call(request("/us/bucket").build()))

    suspend fun usBucketAdd(title: String, kind: String) {
        call(post("/us/bucket", JSONObject().put("title", title).put("kind", kind)))
    }

    suspend fun usSwipe(id: Int, vote: String): Boolean =
        call(post("/us/bucket/$id/swipe", JSONObject().put("vote", vote))).optBoolean("match")

    suspend fun usDone(id: Int, note: String) {
        call(post("/us/bucket/$id/done", JSONObject().put("note", note)))
    }

    suspend fun usProposals(): List<DateProposal> = UsParse.proposals(call(request("/us/date/proposals").build()))

    /** "Who sees what" (`/household/privacy`, `features.household`) in [lang] (en | de). */
    suspend fun privacyPage(lang: String): PrivacyPage = PrivacyParse.page(call(request("/household/privacy?lang=$lang").build()))

    suspend fun usAsk(n: Int, surprise: Boolean): String =
        call(post("/us/date/ask", JSONObject().put("n", n).put("surprise", surprise))).optString("text")

    // --- Learning (`/learn/...`, `features.learning`) ---
    suspend fun learnToday(): LearnToday = LearnParse.today(call(request("/learn/today").build()))

    suspend fun learnProgress(): LearnProgress = LearnParse.progress(call(request("/learn/progress").build()))

    /** [clientId] makes a retry of a queued offline rating count once (the server remembers it). */
    suspend fun learnReview(cardId: Int, rating: Int, seconds: Int, clientId: String? = null): ReviewResult =
        LearnParse.review(
            call(post("/learn/review", JSONObject().put("card_id", cardId).put("rating", rating).put("seconds", seconds).apply { clientId?.let { put("client_id", it) } })),
        )

    suspend fun learnVocab(q: String, status: String?, source: String?, offset: Int): VocabPage =
        LearnParse.vocab(call(request("/learn/vocab?" + VocabLogic.query(q, status, source, offset)).build()))

    /** Makes the cards due now so the next session starts with them (`POST /learn/practice`). */
    suspend fun learnPractice(ids: Collection<Int>) {
        call(post("/learn/practice", JSONObject().put("card_ids", JSONArray(ids.toList()))))
    }

    suspend fun learnSettings(patch: JSONObject): LearnSettings = LearnParse.settings(call(post("/learn/settings", patch)))

    // --- Mail triage (`/mail*`, `features.mail`, the Post tab) ---
    suspend fun mail(): MailOverview = MailLogic.parseOverview(call(request("/mail").build()))

    suspend fun mailSync(): Int = call(post("/mail/sync", JSONObject())).optInt("added")

    /** `{mail, body}`: the text is fetched from the mail server on open. */
    suspend fun mailDetail(id: Int): Triple<MailItem, String, MailDraft?> {
        val o = call(request("/mail/$id").build())
        val draft = o.optJSONObject("draft")?.let { MailLogic.parseDraft(it) }
        return Triple(MailLogic.parseItem(o.getJSONObject("mail")), o.optString("body"), draft)
    }

    /** Drops the reply draft Jarvis prepared ahead (`DELETE /mail/{id}/draft`). */
    suspend fun mailDraftDiscard(id: Int) {
        call(request("/mail/$id/draft").delete().build())
    }

    /** One redacted Claude call: (summary, what was replaced). */
    suspend fun mailSummary(id: Int): Pair<String, String> {
        val o = call(post("/mail/$id/summary", JSONObject()))
        return o.optString("summary") to MailLogic.redactedLine(o.optJSONObject("redacted"))
    }

    suspend fun mailDraft(id: Int, hint: String, current: String): Pair<MailDraft, String> {
        val o = call(post("/mail/$id/draft", JSONObject().put("hint", hint).put("current", current)))
        return MailLogic.parseDraft(o.getJSONObject("draft")) to MailLogic.redactedLine(o.optJSONObject("redacted"))
    }

    /** Only after the review tick; returns the `mailto:` link the phone opens (the server never sends). */
    suspend fun mailSend(id: Int, d: MailDraft, reviewed: Boolean): String =
        call(post("/mail/$id/send", JSONObject().put("to", d.to).put("subject", d.subject).put("body", d.body).put("reviewed", reviewed))).optString("mailto")

    suspend fun mailArchive(ids: List<Int>, markRead: Boolean): Int =
        call(post("/mail/archive", JSONObject().put("ids", JSONArray(ids)).put("mark_read", markRead))).optInt("archived")

    suspend fun mailUnsubscribe(id: Int, confirm: Boolean): JSONObject =
        call(post("/mail/$id/unsubscribe", JSONObject().put("confirm", confirm)))

    suspend fun mailPatch(id: Int, patch: JSONObject): MailItem =
        MailLogic.parseItem(call(request("/mail/$id").patch(patch.toString().toRequestBody(JSON)).build()).getJSONObject("mail"))

    // --- Lists (`/lists*`, `features.lists`) ---
    suspend fun lists(archived: Boolean = false): ListsOverview {
        val o = call(request("/lists" + if (archived) "?archived=true" else "").build())
        return ListsOverview(ListsLogic.parseSummaries(o.optJSONArray("lists")), o.optBoolean("can_share"), o.optString("partner"))
    }

    suspend fun listGet(id: String): ListDetail = ListsLogic.parseDetail(call(request("/lists/$id").build()).getJSONObject("list"))

    suspend fun listCreate(name: String): ListSummary =
        ListsLogic.parseSummary(call(post("/lists", JSONObject().put("name", name))).getJSONObject("list"))

    suspend fun listPatch(id: String, patch: JSONObject): ListDetail =
        ListsLogic.parseDetail(call(request("/lists/$id").patch(patch.toString().toRequestBody(JSON)).build()).getJSONObject("list"))

    suspend fun listShare(id: String, shared: Boolean): ListDetail =
        ListsLogic.parseDetail(call(post("/lists/$id/share", JSONObject().put("shared", shared))).getJSONObject("list"))

    suspend fun listDelete(id: String) {
        call(request("/lists/$id").delete().build())
    }

    suspend fun listItemAdd(id: String, text: String, clientId: String): List<ListItem> =
        ListsLogic.parseItems(call(post("/lists/$id/items", JSONObject().put("text", text).put("client_id", clientId))).optJSONArray("items"))

    suspend fun listItemDone(id: String, itemId: Int, done: Boolean) {
        call(request("/lists/$id/items/$itemId").patch(JSONObject().put("done", done).toString().toRequestBody(JSON)).build())
    }

    suspend fun listItemText(id: String, itemId: Int, text: String) {
        call(request("/lists/$id/items/$itemId").patch(JSONObject().put("text", text).toString().toRequestBody(JSON)).build())
    }

    /** An offline add/tick by client id (`PUT .../items/by-client/{cid}`): creates the item once, then sets done; returns its id. */
    suspend fun listItemUpsert(id: String, clientId: String, text: String?, done: Boolean?): Int? {
        val body = JSONObject().apply {
            text?.let { put("text", it) }
            done?.let { put("done", it) }
        }
        return call(request("/lists/$id/items/by-client/${enc(clientId)}").put(body.toString().toRequestBody(JSON)).build())
            .optJSONObject("item")?.optInt("id")?.takeIf { it > 0 }
    }

    suspend fun listItemDelete(id: String, itemId: Int) {
        call(request("/lists/$id/items/$itemId").delete().build())
    }

    suspend fun listOrder(id: String, order: List<Int>) {
        call(post("/lists/$id/order", JSONObject().put("items", JSONArray(order))))
    }

    // --- Notes and journal (`/notes*`, `/journal*`, `features.notes`) ---
    private fun enc(s: String) = java.net.URLEncoder.encode(s, "UTF-8")

    suspend fun notes(tag: String = ""): List<Note> =
        NotesLogic.parseList(call(request("/notes" + if (tag.isBlank()) "" else "?tag=" + enc(tag)).build()).optJSONArray("notes"))

    suspend fun notesSearch(q: String): List<Note> =
        NotesLogic.parseList(call(request("/notes/search?q=" + enc(q)).build()).optJSONArray("results"))

    /** [clientId] makes a replay from the offline queue harmless (the server ignores a repeated id). */
    suspend fun noteAdd(text: String, clientId: String? = null) {
        call(post("/notes", JSONObject().put("text", text).apply { clientId?.let { put("client_id", it) } }))
    }

    suspend fun notePin(id: Int, pinned: Boolean) {
        call(post("/notes/$id/pin", JSONObject().put("pinned", pinned)))
    }

    suspend fun noteEdit(id: Int, text: String) {
        call(request("/notes/$id").patch(JSONObject().put("text", text).toString().toRequestBody(JSON)).build())
    }

    suspend fun noteDelete(id: Int) {
        call(request("/notes/$id").delete().build())
    }

    suspend fun journal(): List<Note> = NotesLogic.parseList(call(request("/journal").build()).optJSONArray("days"))

    /** [base] = the text (or the texts, a JSONArray) this one replaces: if the day changed elsewhere meanwhile, the server keeps both. */
    suspend fun journalPut(day: String, text: String, base: Any) {
        call(request("/journal/$day").put(JSONObject().put("text", text).put("base", base).toString().toRequestBody(JSON)).build())
    }

    // --- Ideas inbox (`/ideas`) and What Jarvis learned (`/learned`) ---
    suspend fun ideas(): List<IdeaItem> = NotesLogic.parseIdeas(call(request("/ideas").build()).optJSONArray("ideas"))

    suspend fun ideaAdd(text: String, clientId: String) {
        call(post("/ideas", JSONObject().put("text", text).put("client_id", clientId)))
    }

    suspend fun ideaDelete(id: String) {
        call(request("/ideas/${enc(id)}").delete().build())
    }

    suspend fun learned(): List<LearnedItem> = NotesLogic.parseLearned(call(request("/learned").build()).optJSONArray("items"))

    suspend fun learnedEdit(id: String, text: String) {
        call(request("/learned/${enc(id)}").patch(JSONObject().put("text", text).toString().toRequestBody(JSON)).build())
    }

    suspend fun learnedForget(id: String) {
        call(request("/learned/${enc(id)}").delete().build())
    }

    // --- Connections (`/connections`,`/calendar/sync`, `/commands`, `/home`, Hue, mail) ---
    suspend fun connections(): JSONObject = call(request("/connections").build())

    suspend fun saveConnection(name: String, settings: JSONObject): JSONObject = call(post("/connections/$name", settings))

    /** Lidl Plus login: `{auth_url, state}` to open in the in-app WebView. */
    suspend fun lidlAuth(): Pair<String, String> =
        call(request("/connections/lidl/auth").build()).let { it.getString("auth_url") to it.getString("state") }

    /** Hands the intercepted redirect URL to the server; answers `{connected, account}`. */
    /** "Sync now": `{new_receipts, proposed, to_stock, to_review}`; 429 (ApiException.code) inside the 60 s cooldown. */
    suspend fun lidlSync(): JSONObject = call(post("/connections/lidl/sync", JSONObject()))

    suspend fun lidlCallback(state: String, url: String): JSONObject =
        call(post("/connections/lidl/callback", JSONObject().put("state", state).put("url", url)))

    /** Unmatched Lidl receipt names: `{items: [{name, clean, count, suggestions}]}`. */
    suspend fun lidlReview(): JSONObject = call(request("/lidl/review").build())

    /** [action] map (existing [product]) | new (create [product]) | ignore. */
    suspend fun lidlResolve(name: String, action: String, product: String): JSONObject =
        call(post("/lidl/review", JSONObject().put("name", name).put("action", action).put("product", product)))

    /** Maps every review name that has exactly one strong suggestion; returns `{mapped, pairs, remaining}`. */
    suspend fun lidlMapAll(): JSONObject = call(post("/lidl/review/map-all", JSONObject().put("confirm", true)))

    suspend fun deleteConnection(name: String): JSONObject = call(request("/connections/$name").delete().build())

    suspend fun calendarSync(body: JSONObject): JSONObject = call(post("/calendar/sync", body))

    suspend fun commands(): JSONObject = call(request("/commands").build())

    suspend fun ack(id: String, result: JSONObject) {
        call(post("/commands/$id/ack", JSONObject().put("result", result)))
    }

    /** `POST /home {lat, lon, label}`: weather, warnings and transit stop follow. */
    suspend fun setHomeLocation(lat: Double, lon: Double, label: String): JSONObject =
        call(post("/home", JSONObject().put("lat", lat).put("lon", lon).put("label", label)))

    suspend fun huePair(): JSONObject = call(post("/home/hue/pair", JSONObject()))

    suspend fun huePairStatus(): JSONObject = call(request("/home/hue/pair").build())

    suspend fun saveMail(body: JSONObject): JSONObject = call(post("/connections/mail", body))

    suspend fun mailStatus(): JSONObject = call(request("/connections/mail").build())

    /** A one-time `/app-login?t=…` path (valid 60 s) that signs the dashboard WebView in. */
    suspend fun dashboardSession(): String = call(post("/dashboard-session", JSONObject())).getString("path")

    /** Absolute URL for a server-relative file link. */
    fun resolve(path: String): String = baseUrl.toHttpUrl().resolve(path)?.toString() ?: path

    // ---- vault (ciphertext only; encryption happens in vault/VaultCrypto before any of these) ----

    /** `{config, items}`; config null = not set up. */
    suspend fun vaultIndex(): JSONObject = call(request("/vault").build())

    suspend fun vaultSetConfig(body: JSONObject): JSONObject =
        call(request("/vault/config").put(body.toString().toRequestBody(JSON)).build())

    /** Create or replace an item; [body] carries the base64 ciphertext in `data`. */
    suspend fun vaultPut(id: String, body: JSONObject): JSONObject = withContext(Dispatchers.IO) {
        uploadHttp.newCall(request("/vault/items/$id").put(body.toString().toRequestBody(JSON)).build()).execute().use { r ->
            val b = r.body.string()
            if (!r.isSuccessful) throw ApiException(r.code, runCatching { JSONObject(b).optString("detail") }.getOrNull()?.ifEmpty { null } ?: "HTTP ${r.code}")
            JSONObject(b)
        }
    }

    suspend fun vaultRename(id: String, body: JSONObject): JSONObject =
        call(request("/vault/items/$id").patch(body.toString().toRequestBody(JSON)).build())

    suspend fun vaultBlob(id: String): ByteArray = withContext(Dispatchers.IO) {
        downloadHttp.newCall(request("/vault/items/$id/blob").build()).execute().use { r ->
            if (!r.isSuccessful) throw ApiException(r.code, "HTTP ${r.code}")
            r.body.bytes()
        }
    }

    suspend fun vaultDelete(id: String) {
        call(request("/vault/items/$id").delete().build())
    }

    companion object {
        /** versionName of the app, set once at startup; sent as `X-App-Version` on every call. */
        @Volatile var appVersion: String = ""

        private val JSON = "application/json".toMediaType()
        private val http: OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .build()
        private val pingHttp: OkHttpClient = http.newBuilder().connectTimeout(5, TimeUnit.SECONDS).readTimeout(5, TimeUnit.SECONDS).build()
        private val uploadHttp: OkHttpClient = http.newBuilder()
            .writeTimeout(120, TimeUnit.SECONDS)
            .readTimeout(120, TimeUnit.SECONDS)
            .build()
        private val downloadHttp: OkHttpClient = http.newBuilder().readTimeout(120, TimeUnit.SECONDS).build()
        // The server sends a ping every 15 s; anything silent for 45 s is dead.
        private val sseHttp: OkHttpClient = http.newBuilder().readTimeout(45, TimeUnit.SECONDS).build()
    }
}

package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.BarcodeHit
import io.github.jarvis.companion.data.Coverage
import io.github.jarvis.companion.data.DuplicateRow
import io.github.jarvis.companion.data.KitchenParse
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.OpSender
import io.github.jarvis.companion.data.PriceSeries
import io.github.jarvis.companion.data.PurchaseItem
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.RecipeDetail
import io.github.jarvis.companion.data.RecipeSummary
import io.github.jarvis.companion.data.ShopEntry
import io.github.jarvis.companion.data.ShoppingOffline
import io.github.jarvis.companion.data.StockRow
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.UseItUp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

/** In-memory dish photo cache (decoded bitmaps; a 320 px thumb is ~0.4 MB, a full photo ~5 MB). */
private const val PHOTO_CACHE_BYTES = 32 * 1024 * 1024

/** The barcode being confirmed: [hit] is null while the lookup runs or when it failed. */
data class ScanCandidate(val barcode: String, val hit: BarcodeHit? = null, val looking: Boolean = true)

data class KitchenUi(
    val shopping: List<ShopEntry> = emptyList(),
    val stock: List<StockRow> = emptyList(),
    val locations: List<String> = emptyList(),
    val expiringIds: Set<Int> = emptySet(),
    val recipes: List<RecipeSummary> = emptyList(),
    val cookable: Map<Int, Coverage> = emptyMap(),
    val detail: RecipeDetail? = null,
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val error: String? = null,
    val notice: String? = null,
    val candidate: ScanCandidate? = null,
    val purchases: List<PurchaseItem> = emptyList(),
    val sending: Boolean = false,
    /** "Add 23.40 € groceries?" after the last item of a shopping trip was checked off. */
    val expenseOffer: ExpenseOffer? = null,
    /** This instance's name (`/status`), to mark rows another instance added. */
    val me: String = "",
    /** Products stocked in two places ("In two places" on the stock list). */
    val duplicates: List<DuplicateRow> = emptyList(),
    /** "Use it up": stock expiring soon and the top recipes for it (null = not loaded / older server). */
    val useItUp: UseItUp? = null,
    /** Recipe drafts waiting for review (Recipes tab; older servers: none). */
    val drafts: List<io.github.jarvis.companion.data.DraftSummary> = emptyList(),
    /** Recipes tab shows only what the stock can make ("What can I cook?"). */
    val cookView: Boolean = false,
    /** The barcode scanner should start as soon as the Kitchen page shows ("Scan purchases"). */
    val scanRequest: Boolean = false,
    /** A dish photo is being uploaded or removed (recipe detail shows a spinner). */
    val photoBusy: Boolean = false,
    /** No connection: the page shows the copy of [asOf] (0 = nothing was ever loaded on this phone). */
    val offline: Boolean = false,
    val asOf: Long = 0,
)

/** The offer to book a shopping trip as an expense: the usual amount of the category (from the ledger). */
data class ExpenseOffer(val cents: Long, val currency: String, val category: String = "groceries")

/** Pure rule: a trip is done when the last open item was just checked off. */
object KitchenOffer {
    fun tripFinished(before: Int, after: Int) = before > 0 && after == 0
}

/** Kitchen page state: loads `/kitchen/...` and runs the scan-purchases session. */
class KitchenController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val onError: (Exception) -> Unit,
    private val str: Strings,
    private val offerEnabled: () -> Boolean = { false },
    private val cache: OfflineCache? = null,
    liveGapMs: Long = LiveReload.GAP_MS,
    private val me: () -> String = { "" },
) {
    private val _state = MutableStateFlow(KitchenUi(purchases = cache?.getJson(PURCHASES)?.let(KitchenParse::purchases).orEmpty()))
    val state: StateFlow<KitchenUi> = _state

    /** The guided stock take (Kitchen → Stock take). */
    val stockTake = StockTakeController(scope, api, str) { refresh() }

    /** Kitchen → Fridge: eat-soon list with Ate some / Used up / Thrown away (hidden on an older server). */
    val fridge = FridgeController(scope, api, str) { refresh() }

    /** Kitchen → Week: the meal plan (`features.mealplan`); shopping/stock reload after it changed them. */
    val week = MealPlanController(scope, api, str, onError, onShopping = { refresh() }, onStock = { refresh() }, live = { live })

    /** Add recipe (Link · Photo · Text · Manual) and the draft review. */
    val recipeAdd = RecipeAddController(scope, api, str) { reloadRecipes() }

    /** Reloads what the other person (or a chat) changed while the app is open (`data.changed`). */
    val live = LiveReload(scope, ::reloadQuietly, gapMs = liveGapMs)

    /**
     * Without spinner or error text: a failed quiet reload leaves the page as it is. The list goes through [setShopping],
     * so this phone's unsent changes (also deletes inside their undo time) stay on top of it; an answer that crossed a
     * change on its way to the server may be older than that change, so it is dropped and asked for again.
     */
    private suspend fun reloadQuietly(areas: Set<String>) {
        val a = api() ?: return
        if (_state.value.offline) refresh() // the page still shows the kept copy: load all of it
        else if (_state.value.loaded) {
            if ("shopping" in areas) {
                val stamp = live.stamp()
                runCatching { a.kitchenShopping() }.onSuccess { l -> if (live.unchangedSince(stamp)) setShopping(l) else live.again("shopping") }
            }
            if ("stock" in areas) {
                runCatching { reloadStock(a) }
                fridge.reloadQuietly()
            }
        }
        if (week.state.value.loaded) week.reloadQuietly() // missing items depend on list and stock too
    }

    /** Recipes, cookable and pending drafts after a draft was made, saved or discarded. */
    fun reloadRecipes() {
        val a = api() ?: return
        scope.launch {
            runCatching {
                val rec = a.kitchenRecipes()
                val cook = a.kitchenCookable().associateBy { c -> c.recipeId }
                val drafts = runCatching { a.recipeDrafts() }.getOrDefault(emptyList())
                _state.update { it.copy(recipes = rec, cookable = cook, drafts = drafts) }
            }
        }
    }

    // --- shopping list: the server's rows with this phone's unsent changes on top ---
    private var serverShopping: List<ShopEntry> = emptyList()

    /** Counts the answers to writes: a list that was asked for before such an answer is older and must not replace it. */
    private var writes = 0

    private fun shoppingOps(): List<QueuedOp> = offline?.state?.value?.pending.orEmpty()

    private fun showShopping() = _state.update { it.copy(shopping = ShoppingOffline.withPending(serverShopping, shoppingOps())) }

    /** The server's list as just answered: shown, and kept for the next start without a connection. */
    private fun setShopping(items: List<ShopEntry>) {
        serverShopping = items
        cache?.put(SHOPPING, KitchenParse.shoppingJson(items))
        showShopping()
    }

    /** Runs a write whose answer is the new list. */
    private suspend fun writeShopping(call: suspend () -> List<ShopEntry>): List<ShopEntry> =
        live.writing { call().also { writes++; setShopping(it) } }

    /** Like [writes], for the stock. */
    private var stockWrites = 0

    /** The stock as a write answered it. */
    private fun setStock(rows: List<StockRow>, locations: List<String>) {
        stockWrites++
        _state.update { it.copy(stock = rows, locations = locations) }
    }

    /** The last good copies of all tabs, shown until the server answers; [failed] = it did not (no connection). */
    private fun showCached(failed: Boolean) {
        fun get(key: String) = cache?.getJson(key)
        val shop = get(SHOPPING)
        if (!_state.value.loaded && shop != null) {
            serverShopping = KitchenParse.shopping(shop)
            val stock = get(STOCK)
            _state.update {
                it.copy(
                    stock = stock?.let(KitchenParse::stock).orEmpty(),
                    locations = stock?.let(KitchenParse::locations).orEmpty(),
                    expiringIds = get(EXPIRING)?.let(KitchenParse::stock).orEmpty().map { r -> r.id }.toSet(),
                    recipes = get(RECIPES)?.let(KitchenParse::recipes).orEmpty(),
                    cookable = get(COOKABLE)?.let(KitchenParse::cookable).orEmpty().associateBy { r -> r.recipeId },
                    loaded = true, me = me(),
                )
            }
        }
        showShopping()
        if (failed) _state.update { it.copy(loading = false, offline = true, asOf = cache?.savedAt(SHOPPING) ?: 0, error = null) }
    }

    private suspend fun fetch(a: Api, key: String, query: String = ""): JSONObject = a.json("GET", "/$key$query").also { cache?.put(key, it) }

    fun refresh() {
        val a = api() ?: return
        if (!_state.value.loaded) showCached(failed = false)
        _state.update { it.copy(loading = true) }
        val before = writes
        val stockBefore = stockWrites
        scope.launch {
            try {
                // coroutineScope: a failing async child must throw here (caught below), not cancel the launch and crash
                kotlinx.coroutines.coroutineScope {
                val shop = async { a.kitchenShopping() }
                val stock = async { fetch(a, STOCK).let { KitchenParse.stock(it) to KitchenParse.locations(it) } }
                val exp = async { KitchenParse.stock(fetch(a, EXPIRING, "?days=3")) }
                val rec = async { KitchenParse.recipes(fetch(a, RECIPES)) }
                val cook = async { KitchenParse.cookable(fetch(a, COOKABLE, "?limit=50")) }
                val dups = async { runCatching { a.kitchenDuplicates() }.getOrDefault(emptyList()) } // older servers: none
                val useUp = async { runCatching { a.kitchenUseItUp() }.getOrNull() } // older servers: no section
                val drafts = async { runCatching { a.recipeDrafts() }.getOrDefault(emptyList()) } // older servers: none
                val list = shop.await()
                if (writes == before) setShopping(list)
                val (rows, locs) = stock.await()
                _state.update {
                    it.copy(
                        stock = if (stockWrites == stockBefore) rows else it.stock,
                        locations = locs,
                        expiringIds = exp.await().map { r -> r.id }.toSet(),
                        recipes = rec.await(),
                        cookable = cook.await().associateBy { c -> c.recipeId },
                        duplicates = dups.await(),
                        useItUp = useUp.await(),
                        drafts = drafts.await(),
                        loaded = true,
                        loading = false,
                        error = null,
                        offline = false,
                        me = me(),
                    )
                }
                }
            } catch (e: Exception) {
                if (OfflineLogic.isOffline(e)) showCached(failed = true)
                else _state.update { it.copy(loading = false, offline = false, error = e.message ?: "$e") }
            }
        }
    }

    /** Receipt price history of one product for the stock dialog; null when there is none (or no server). */
    suspend fun prices(name: String): PriceSeries? {
        val a = api() ?: return null
        return runCatching { a.kitchenPrices(name) }.getOrNull()
    }

    fun clear() {
        serverShopping = emptyList()
        _state.update { KitchenUi() }
    }

    fun dismissNotice() = _state.update { it.copy(notice = null) }

    /** Entry points of the Apps tools: the Recipes tab on the cookable view, or straight into the scanner. */
    fun enter(view: String?) = _state.update { it.copy(cookView = view == "cookable", scanRequest = view == "scan") }

    fun showAllRecipes() = _state.update { it.copy(cookView = false) }

    fun scanStarted() = _state.update { it.copy(scanRequest = false) }

    // --- shopping ---
    // Every change goes into the outbox first (kept on disk) and is sent from there, so it survives a dead spot, an
    // app restart and a refresh that still carries the old list.

    /** The shared outbox; set by the view model (registers the shopping senders). */
    var offline: OfflineController? = null
        set(v) {
            field = v
            if (v == null) return
            v.register(QueuedOp.SHOPPING) { a, op -> reportRefusal { sendAdd(a, op) } }
            v.register(QueuedOp.SHOP_EDIT) { a, op -> reportRefusal { sendEdit(a, op) } }
            scope.launch { v.state.collect { showShopping() } } // sent, refused, discarded: the list follows
        }

    fun addShopping(name: String, qty: Double?, unit: String?) {
        if (name.isBlank()) return
        offline?.submit(QueuedOp.SHOPPING, OfflineLogic.newId(), ShoppingOffline.addOp(name, qty, unit).toString())
        showShopping()
    }

    /** A refusal (not a missing connection) is said once; the change stays in the sync list as "refused". */
    private suspend fun reportRefusal(send: suspend () -> Unit) {
        try {
            send()
        } catch (e: Exception) {
            if (OfflineLogic.verdict(e) == OfflineLogic.Verdict.REFUSED && e !is kotlinx.coroutines.CancellationException) onError(e)
            throw e
        }
    }

    private suspend fun sendAdd(a: Api, op: QueuedOp) {
        sent(a, op)
        if (JSONObject(op.text).optBoolean(ShoppingOffline.BOUGHT)) reloadStockSoon(a)
    }

    private suspend fun sendEdit(a: Api, op: QueuedOp) {
        sent(a, op)
        if (JSONObject(op.text).optString("action") == ShoppingOffline.CHECK) reloadStockSoon(a)
    }

    private suspend fun sent(a: Api, op: QueuedOp) = OpSender.send(a, op)?.let { o -> writeShopping { KitchenParse.shopping(o) } }

    private fun reloadStockSoon(a: Api) = scope.launch { runCatching { reloadStock(a) } }

    /** Ticks an entry off (bought → into stock); the row disappears right away. */
    fun check(id: Int) {
        val before = _state.value.shopping.size
        val local = ShoppingOffline.localAdd(shoppingOps(), id)
        if (local != null) offline?.submit(QueuedOp.SHOPPING, local.id, JSONObject(local.text).put(ShoppingOffline.BOUGHT, true).toString())
        else submitEdit(ShoppingOffline.CHECK, id)
        showShopping()
        if (KitchenOffer.tripFinished(before, _state.value.shopping.size)) suggestExpense()
    }

    private fun submitEdit(action: String, id: Int) {
        val name = serverShopping.firstOrNull { it.id == id }?.text.orEmpty()
        offline?.submit(QueuedOp.SHOP_EDIT, ShoppingOffline.editId(action, id), ShoppingOffline.edit(action, id, name).toString())
    }

    /** Looks up the usual grocery amount and offers to book it (only when the Money tab exists). */
    private fun suggestExpense() {
        val a = api() ?: return
        if (!offerEnabled()) return
        scope.launch {
            runCatching { a.moneySuggest("groceries") }.getOrNull()?.let { (cents, cur) ->
                if (cents != null && cents > 0) _state.update { it.copy(expenseOffer = ExpenseOffer(cents, cur)) }
            }
        }
    }

    fun dismissOffer() = _state.update { it.copy(expenseOffer = null) }

    fun removeShopping(id: Int) {
        val local = ShoppingOffline.localAdd(shoppingOps(), id)
        val key = ShoppingOffline.editId(ShoppingOffline.REMOVE, id)
        val row = _state.value.shopping.firstOrNull { it.id == id }
        if (local?.tried == true) offline?.submitHeld(QueuedOp.SHOP_EDIT, local.id, ShoppingOffline.cancel(local).toString()) // the server may have it
        else if (local != null) offline?.drop(local.id)
        else offline?.submitHeld(QueuedOp.SHOP_EDIT, key, ShoppingOffline.edit(ShoppingOffline.REMOVE, id, row?.text.orEmpty()).toString())
        showShopping()
        _undo.tryEmit(Undo {
            // same client id: never added twice; once it was cancelled on the server that id is used up
            if (local != null) offline?.let { q -> q.submit(QueuedOp.SHOPPING, if (local.tried && !q.has(local.id)) OfflineLogic.newId() else local.id, local.text) }
            else if (offline?.takeBack(key) == false) row?.let { addShopping(it.text, it.qty, it.unit) }
            showShopping()
        })
    }

    private val _undo = MutableSharedFlow<Undo>(extraBufferCapacity = 4)

    /** Emits after each deleted shopping item so the page can offer Undo. */
    val undo: SharedFlow<Undo> = _undo

    // --- stock ---
    /** Changes a row by [delta] (in its own unit); `remove` when negative. */
    fun bump(row: StockRow, delta: Double) {
        val body = JSONObject().put("action", if (delta >= 0) "add" else "remove").put("name", row.name)
            .put("qty", kotlin.math.abs(delta)).put("unit", row.unit).put("location", row.location)
        stock(body)
    }

    fun setQty(row: StockRow, qty: Double) =
        stock(JSONObject().put("action", "set").put("name", row.name).put("qty", qty).put("unit", row.unit).put("location", row.location))

    /** Keep only [keep] (a place key) for a product stocked in two places, or "both" to dismiss it. */
    fun keepOnly(d: DuplicateRow, keep: String) {
        _state.update { s -> s.copy(duplicates = s.duplicates.filter { it.productId != d.productId }) }
        run { a ->
            a.kitchenDuplicatesKeep(d.productId, keep)
            if (keep != "both") reloadStock(a)
        }
    }

    /** Moves one stock row (all of it) to another place; the stock reloads from the server's answer. */
    fun moveStock(row: StockRow, to: String) = run { a ->
        val (rows, locs) = a.kitchenStockMove(row.name, to, row.location)
        setStock(rows, locs)
        reloadStock(a)
    }

    fun deleteStock(row: StockRow) {
        if (row.always) setAlways(row, false)
        else stock(JSONObject().put("action", "remove").put("name", row.name).put("location", row.location))
    }

    /** Always at home, without an amount; off: not in the stock any more. */
    fun setAlways(row: StockRow, on: Boolean) = stock(JSONObject().put("action", "always").put("name", row.name).put("on", on))

    fun addStock(name: String, qty: Double?, unit: String?, location: String?) {
        if (name.isBlank()) return
        stock(JSONObject().put("action", "add").put("name", name.trim()).apply {
            qty?.let { put("qty", it) }
            unit?.takeIf { it.isNotBlank() }?.let { put("unit", it.trim()) }
            location?.takeIf { it.isNotBlank() }?.let { put("location", it) }
        })
    }

    private fun stock(body: JSONObject) = run { a ->
        val (rows, locs) = a.kitchenStockAction(body)
        setStock(rows, locs)
        reloadShopping(a) // falling below min_qty can add an auto entry
    }

    // --- recipes ---
    fun openRecipe(id: Int) = run { a ->
        val d = a.kitchenRecipe(id)
        _state.update { it.copy(detail = d) }
    }

    fun closeRecipe() = _state.update { it.copy(detail = null) }

    fun editRecipe(id: Int) {
        closeRecipe()
        recipeAdd.openSaved(id)
    }

    fun deleteRecipe(id: Int) = run { a ->
        a.kitchenRecipeDelete(id)
        _state.update { s -> s.copy(detail = s.detail?.takeIf { it.summary.id != id }, recipes = s.recipes.filter { it.id != id }, notice = str.get(R.string.ui_recipe_deleted)) }
        reloadRecipes()
    }

    // --- dish photos ---
    private val photoCache = object : android.util.LruCache<String, android.graphics.Bitmap>(PHOTO_CACHE_BYTES) {
        override fun sizeOf(key: String, value: android.graphics.Bitmap) = value.byteCount
    }

    /** Decoded dish photo ([thumb]: 320 px) from the in-memory cache or the server; null when missing/failed. */
    suspend fun recipePhoto(path: String, thumb: Boolean): android.graphics.Bitmap? {
        val key = (if (thumb) "t:" else "f:") + path
        photoCache.get(key)?.let { return it }
        val a = api() ?: return null
        return try {
            val bytes = a.kitchenRecipeImage(path, thumb) ?: return null
            val bmp = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) {
                android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            }
            bmp?.also { photoCache.put(key, it) }
        } catch (_: Exception) {
            null
        }
    }

    /** Uploads [file] (camera or gallery copy, deleted afterwards) as the recipe's dish photo. */
    fun setRecipePhoto(id: Int, file: java.io.File) = photoJob(id, file) { a -> a.kitchenRecipeImageUpload(id, file) }

    fun removeRecipePhoto(id: Int) = photoJob(id, null) { a -> a.kitchenRecipeImageDelete(id) }

    private fun photoJob(id: Int, file: java.io.File?, block: suspend (Api) -> Unit) {
        val a = api()
        if (a == null) {
            file?.delete()
            return
        }
        _state.update { it.copy(photoBusy = true) }
        scope.launch {
            try {
                block(a)
                val d = a.kitchenRecipe(id)
                _state.update { s ->
                    s.copy(
                        detail = if (s.detail?.summary?.id == id) d else s.detail,
                        recipes = s.recipes.map { r -> if (r.id == id) r.copy(image = d.summary.image) else r },
                    )
                }
            } catch (e: Exception) {
                onError(e)
            } finally {
                file?.delete()
                _state.update { it.copy(photoBusy = false) }
            }
        }
    }

    fun cooked(id: Int) = run { a ->
        a.kitchenCooked(id)
        _state.update { it.copy(notice = str.get(R.string.ui_kitchen_cooked)) }
        reloadStock(a)
        _state.update { it.copy(detail = a.kitchenRecipe(id)) }
    }

    fun shopMissing(id: Int) = run { a ->
        val before = _state.value.shopping.size
        val items = writeShopping { a.kitchenShopMissing(id) }
        val added = (items.size - before).coerceAtLeast(0)
        _state.update { it.copy(notice = if (added > 0) str.get(R.string.ui_kitchen_added_items, added) else str.get(R.string.ui_kitchen_list_updated)) }
    }

    // --- scan purchases ---
    fun lookup(code: String) {
        val a = api() ?: return
        _state.update { it.copy(candidate = ScanCandidate(code)) }
        scope.launch {
            val hit = try {
                a.kitchenBarcode(code)
            } catch (e: Exception) {
                null // offline / Open Food Facts down: let the user type the name
            }
            _state.update { s -> if (s.candidate?.barcode == code) s.copy(candidate = ScanCandidate(code, hit, false)) else s }
        }
    }

    /** The scanned items; kept on the phone until they are sent or discarded. */
    private fun setPurchases(items: List<PurchaseItem>) {
        cache?.put(PURCHASES, JSONObject().put("items", JSONArray(items.map { it.json() })))
        _state.update { it.copy(purchases = items) }
    }

    fun confirm(item: PurchaseItem) {
        setPurchases(_state.value.purchases + item)
        _state.update { it.copy(candidate = null) }
    }

    fun skipCandidate() = _state.update { it.copy(candidate = null) }

    fun removePurchase(index: Int) = setPurchases(_state.value.purchases.filterIndexed { i, _ -> i != index })

    fun discardPurchases() {
        setPurchases(emptyList())
        _state.update { it.copy(candidate = null) }
    }

    fun submitPurchases() {
        val a = api() ?: return
        val items = _state.value.purchases
        if (items.isEmpty() || _state.value.sending) return
        _state.update { it.copy(sending = true) }
        scope.launch {
            try {
                // The confirm sheet always sends a name, so `unknown` stays empty (the name teaches the barcode).
                val (text, _) = live.writing { a.kitchenPurchases(items) }
                setPurchases(_state.value.purchases.drop(items.size)) // what was scanned meanwhile stays
                _state.update { it.copy(sending = false, notice = text) }
                reloadStock(a)
                reloadShopping(a)
            } catch (e: Exception) {
                _state.update { it.copy(sending = false) }
                onError(e)
            }
        }
    }

    private suspend fun reloadStock(a: Api) {
        val before = stockWrites
        val (rows, locs) = a.kitchenStock()
        val exp = a.kitchenExpiring().map { it.id }.toSet()
        val cook = a.kitchenCookable().associateBy { it.recipeId }
        val useUp = runCatching { a.kitchenUseItUp() }.getOrNull()
        _state.update { it.copy(stock = if (stockWrites == before) rows else it.stock, locations = locs, expiringIds = exp, cookable = cook, useItUp = useUp) }
    }

    private suspend fun reloadShopping(a: Api) {
        val before = writes
        val items = a.kitchenShopping()
        if (writes == before) setShopping(items)
    }

    private fun run(block: suspend (Api) -> Unit) {
        val a = api() ?: return
        scope.launch {
            try {
                live.writing { block(a) }
            } catch (e: Exception) {
                onError(e)
                refresh() // undo optimistic changes
            }
        }
    }

    private companion object {
        /** Cache keys = the `/api/v1` paths. */
        const val SHOPPING = "kitchen/shopping"
        const val STOCK = "kitchen/stock"
        const val EXPIRING = "kitchen/expiring"
        const val RECIPES = "kitchen/recipes"
        const val COOKABLE = "kitchen/cookable"

        /** Not an answer of the server: the scan session of this phone. */
        const val PURCHASES = "kitchen/scanned"
    }
}

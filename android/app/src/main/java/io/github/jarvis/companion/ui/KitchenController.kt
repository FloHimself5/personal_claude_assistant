package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.BarcodeHit
import io.github.jarvis.companion.data.Coverage
import io.github.jarvis.companion.data.DuplicateRow
import io.github.jarvis.companion.data.PriceSeries
import io.github.jarvis.companion.data.PurchaseItem
import io.github.jarvis.companion.data.RecipeDetail
import io.github.jarvis.companion.data.RecipeSummary
import io.github.jarvis.companion.data.ShopEntry
import io.github.jarvis.companion.data.StockRow
import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.UseItUp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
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
    private val me: () -> String = { "" },
) {
    private val _state = MutableStateFlow(KitchenUi())
    val state: StateFlow<KitchenUi> = _state

    /** The guided stock take (Kitchen → Stock take). */
    val stockTake = StockTakeController(scope, api, str) { refresh() }

    /** Kitchen → Fridge: eat-soon list with Ate some / Used up / Thrown away (hidden on an older server). */
    val fridge = FridgeController(scope, api, str) { refresh() }

    /** Kitchen → Week: the meal plan (`features.mealplan`); shopping/stock reload after it changed them. */
    val week = MealPlanController(scope, api, str, onError, onShopping = { refresh() }, onStock = { refresh() })

    /** Add recipe (Link · Photo · Text · Manual) and the draft review. */
    val recipeAdd = RecipeAddController(scope, api, str) { reloadRecipes() }

    /** Reloads what the other person (or a chat) changed while the app is open (`data.changed`). */
    val live = LiveReload(scope, ::reloadQuietly)

    /** Without spinner or error text: a failed quiet reload leaves the page as it is. */
    private suspend fun reloadQuietly(areas: Set<String>) {
        val a = api() ?: return
        if (_state.value.loaded) {
            if ("shopping" in areas) runCatching { a.kitchenShopping() }.onSuccess { l -> if (live.idle) _state.update { it.copy(shopping = l) } }
            if ("stock" in areas) runCatching { reloadStock(a) }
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

    fun refresh() {
        val a = api() ?: return
        _state.update { it.copy(loading = true) }
        scope.launch {
            try {
                // coroutineScope: a failing async child must throw here (caught below), not cancel the launch and crash
                kotlinx.coroutines.coroutineScope {
                val shop = async { a.kitchenShopping() }
                val stock = async { a.kitchenStock() }
                val exp = async { a.kitchenExpiring() }
                val rec = async { a.kitchenRecipes() }
                val cook = async { a.kitchenCookable() }
                val dups = async { runCatching { a.kitchenDuplicates() }.getOrDefault(emptyList()) } // older servers: none
                val useUp = async { runCatching { a.kitchenUseItUp() }.getOrNull() } // older servers: no section
                val drafts = async { runCatching { a.recipeDrafts() }.getOrDefault(emptyList()) } // older servers: none
                val (rows, locs) = stock.await()
                _state.update {
                    it.copy(
                        shopping = shop.await(),
                        stock = rows,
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
                        me = me(),
                    )
                }
                }
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = e.message ?: "$e") }
            }
        }
    }

    /** Receipt price history of one product for the stock dialog; null when there is none (or no server). */
    suspend fun prices(name: String): PriceSeries? {
        val a = api() ?: return null
        return runCatching { a.kitchenPrices(name) }.getOrNull()
    }

    fun clear() = _state.update { KitchenUi() }

    fun dismissNotice() = _state.update { it.copy(notice = null) }

    /** Entry points of the Apps tools: the Recipes tab on the cookable view, or straight into the scanner. */
    fun enter(view: String?) = _state.update { it.copy(cookView = view == "cookable", scanRequest = view == "scan") }

    fun showAllRecipes() = _state.update { it.copy(cookView = false) }

    fun scanStarted() = _state.update { it.copy(scanRequest = false) }

    // --- shopping ---
    fun addShopping(name: String, qty: Double?, unit: String?) {
        if (name.isBlank()) return
        val item = JSONObject().put("name", name.trim()).apply {
            qty?.let { put("qty", it) }
            unit?.takeIf { it.isNotBlank() }?.let { put("unit", it.trim()) }
        }
        val a = api() ?: return
        val id = io.github.jarvis.companion.data.OfflineLogic.newId()
        scope.launch {
            try {
                val items = live.writing { a.kitchenShoppingAction(JSONObject().put("action", "add").put("items", JSONArray().put(item)).put("client_id", id)) }
                _state.update { it.copy(shopping = items) }
            } catch (e: Exception) {
                val q = offline
                if (q != null && io.github.jarvis.companion.data.OfflineLogic.isOffline(e)) {
                    q.enqueue(io.github.jarvis.companion.data.QueuedOp.SHOPPING, item.toString(), id)
                } else {
                    onError(e)
                    refresh()
                }
            }
        }
    }

    /** Set by the view model: a shopping add made while the server is unreachable waits there. */
    var offline: OfflineController? = null

    /** Ticks an entry off (bought → into stock); the row disappears right away. */
    fun check(id: Int) {
        val before = _state.value.shopping.size
        _state.update { s -> s.copy(shopping = s.shopping.filter { it.id != id }) }
        shop(JSONObject().put("action", "check").put("id", id), refreshStock = true)
        if (KitchenOffer.tripFinished(before, _state.value.shopping.size)) suggestExpense()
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
        _state.update { s -> s.copy(shopping = s.shopping.filter { it.id != id }) }
        shop(JSONObject().put("action", "remove").put("id", id))
    }

    private fun shop(body: JSONObject, refreshStock: Boolean = false) = run { a ->
        val items = live.writing { a.kitchenShoppingAction(body) }
        _state.update { it.copy(shopping = items) }
        if (refreshStock) reloadStock(a)
    }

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
        _state.update { it.copy(stock = rows, locations = locs) }
        reloadStock(a)
    }

    fun deleteStock(row: StockRow) = stock(JSONObject().put("action", "remove").put("name", row.name).put("location", row.location))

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
        _state.update { it.copy(stock = rows, locations = locs) }
        reloadShopping(a) // falling below min_qty can add an auto entry
    }

    // --- recipes ---
    fun openRecipe(id: Int) = run { a ->
        val d = a.kitchenRecipe(id)
        _state.update { it.copy(detail = d) }
    }

    fun closeRecipe() = _state.update { it.copy(detail = null) }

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
        val items = a.kitchenShopMissing(id)
        val added = (items.size - before).coerceAtLeast(0)
        _state.update { it.copy(shopping = items, notice = if (added > 0) str.get(R.string.ui_kitchen_added_items, added) else str.get(R.string.ui_kitchen_list_updated)) }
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

    fun confirm(item: PurchaseItem) = _state.update { it.copy(candidate = null, purchases = it.purchases + item) }

    fun skipCandidate() = _state.update { it.copy(candidate = null) }

    fun removePurchase(index: Int) = _state.update { s -> s.copy(purchases = s.purchases.filterIndexed { i, _ -> i != index }) }

    fun discardPurchases() = _state.update { it.copy(purchases = emptyList(), candidate = null) }

    fun submitPurchases() {
        val a = api() ?: return
        val items = _state.value.purchases
        if (items.isEmpty() || _state.value.sending) return
        _state.update { it.copy(sending = true) }
        scope.launch {
            try {
                // The confirm sheet always sends a name, so `unknown` stays empty (the name teaches the barcode).
                val (text, _) = a.kitchenPurchases(items)
                _state.update { it.copy(purchases = emptyList(), sending = false, notice = text) }
                reloadStock(a)
                reloadShopping(a)
            } catch (e: Exception) {
                _state.update { it.copy(sending = false) }
                onError(e)
            }
        }
    }

    private suspend fun reloadStock(a: Api) {
        val (rows, locs) = a.kitchenStock()
        val exp = a.kitchenExpiring().map { it.id }.toSet()
        val cook = a.kitchenCookable().associateBy { it.recipeId }
        val useUp = runCatching { a.kitchenUseItUp() }.getOrNull()
        _state.update { it.copy(stock = rows, locations = locs, expiringIds = exp, cookable = cook, useItUp = useUp) }
    }

    private suspend fun reloadShopping(a: Api) {
        val items = a.kitchenShopping()
        _state.update { it.copy(shopping = items) }
    }

    private fun run(block: suspend (Api) -> Unit) {
        val a = api() ?: return
        scope.launch {
            try {
                block(a)
            } catch (e: Exception) {
                onError(e)
                refresh() // undo optimistic changes
            }
        }
    }
}

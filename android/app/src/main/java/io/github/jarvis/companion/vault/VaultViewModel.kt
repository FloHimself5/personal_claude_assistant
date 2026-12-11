package io.github.jarvis.companion.vault

import android.app.Application
import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.TokenStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.UUID

enum class VaultPhase { LOADING, NOT_PAIRED, SETUP, LOCKED, UNLOCKED, OFFLINE }

/** Decrypted content shown on screen: in memory only, wiped when closed or locked. */
class VaultView(val entry: VaultEntry, val name: String, val bytes: ByteArray)

/** Files waiting to go into the vault (share target, chat attach): handled right after unlock. */
data class VaultImport(val uris: List<Uri>, val text: String, val tellChat: Boolean)

data class VaultUi(
    val phase: VaultPhase = VaultPhase.LOADING,
    val items: List<VaultEntry> = emptyList(),
    val busy: String? = null,
    val message: String? = null,
    val hint: String = "",
    val quickUnlock: Boolean = false,
    val canQuickUnlock: Boolean = false,
    val pending: VaultImport? = null,
    /** An import finished: the host closes the screen and goes back to where the user came from. */
    val importDone: Boolean = false,
)

class VaultViewModel(app: Application) : AndroidViewModel(app) {
    private val keys = VaultKeys(app)
    private val store = TokenStore(app)
    private val api: Api? = store.token?.let { t -> store.baseUrl?.let { Api(it, t) } }
    private val repo = api?.let { VaultRepo(it) }
    private var config: VaultConfig? = null

    private val _ui = MutableStateFlow(VaultUi(hint = keys.hint, canQuickUnlock = runCatching { keys.canQuickUnlock() }.getOrDefault(false)))
    val ui: StateFlow<VaultUi> = _ui

    private val _view = MutableStateFlow<VaultView?>(null)
    val view: StateFlow<VaultView?> = _view

    private val onLock: () -> Unit = {
        closeView()
        if (_ui.value.phase == VaultPhase.UNLOCKED) _ui.update { it.copy(phase = VaultPhase.LOCKED, items = it.items.map { e -> if (e.hidden) e.copy(name = null) else e }) }
    }

    init {
        VaultSession.onLock(onLock)
        refresh()
    }

    override fun onCleared() {
        VaultSession.offLock(onLock)
        closeView()
    }

    private fun str(id: Int, vararg args: Any) = getApplication<Application>().getString(id, *args)

    private fun key(): ByteArray? = VaultSession.key(config?.kdf?.salt)

    fun refresh() {
        val r = repo ?: return _ui.update { it.copy(phase = VaultPhase.NOT_PAIRED) }
        viewModelScope.launch {
            try {
                val (cfg, items) = r.index(key(), config?.kdf?.salt ?: VaultSession.salt)
                config = cfg
                val phase = when {
                    cfg == null -> VaultPhase.SETUP
                    key() != null -> VaultPhase.UNLOCKED
                    else -> VaultPhase.LOCKED
                }
                _ui.update { it.copy(phase = phase, items = items, quickUnlock = cfg != null && keys.hasQuickUnlock(cfg.kdf.salt)) }
                if (phase == VaultPhase.UNLOCKED) runPending()
            } catch (e: Exception) {
                _ui.update { it.copy(phase = VaultPhase.OFFLINE, message = str(R.string.vault_err_offline)) }
            }
        }
    }

    fun dismissMessage() = _ui.update { it.copy(message = null) }

    fun queueImport(imp: VaultImport) {
        _ui.update { it.copy(pending = imp) }
        if (_ui.value.phase == VaultPhase.UNLOCKED) runPending()
    }

    // ---- setup / unlock ----

    fun setup(pass: CharArray, confirm: CharArray, hint: String) {
        val r = repo ?: return
        VaultCrypto.passphraseProblem(pass, confirm)?.let {
            pass.fill(' '); confirm.fill(' ')
            return _ui.update { s -> s.copy(message = str(if (it == VaultCrypto.PassProblem.TOO_SHORT) R.string.vault_err_short else R.string.vault_err_mismatch)) }
        }
        confirm.fill(' ')
        keys.hint = hint
        work(str(R.string.vault_busy_deriving)) {
            try {
                val (key, cfg) = r.setup(pass)
                config = cfg
                keys.forgetQuickUnlock()
                VaultSession.unlock(key, cfg.kdf.salt)
                _ui.update { it.copy(phase = VaultPhase.UNLOCKED, hint = keys.hint, items = emptyList()) }
                runPending()
            } finally {
                pass.fill(' ')
            }
        }
    }

    fun unlock(pass: CharArray) {
        val r = repo ?: return
        val cfg = config ?: return
        work(str(R.string.vault_busy_deriving)) {
            val key = try { r.unlock(cfg, pass) } finally { pass.fill(' ') }
            if (key == null) {
                _ui.update { it.copy(message = str(R.string.vault_err_wrong)) }
            } else {
                VaultSession.unlock(key, cfg.kdf.salt)
                refresh()
            }
        }
    }

    /** After a successful biometric / screen-lock check. */
    fun unlockQuick() {
        val cfg = config ?: return
        val key = runCatching { keys.unwrap(cfg.kdf.salt) }.getOrNull()
        if (key == null || !VaultCrypto.verifyCheck(key, cfg.checkNonce, cfg.checkCt)) {
            keys.forgetQuickUnlock()
            _ui.update { it.copy(quickUnlock = false, message = str(R.string.vault_err_quick)) }
            return
        }
        VaultSession.unlock(key, cfg.kdf.salt)
        refresh()
    }

    /** After a successful biometric / screen-lock check: keep a Keystore-wrapped copy of the key. */
    fun enableQuickUnlock() {
        val cfg = config ?: return
        val key = key() ?: return
        runCatching { keys.wrap(key, cfg.kdf.salt) }
            .onSuccess { _ui.update { it.copy(quickUnlock = true, message = str(R.string.vault_quick_on)) } }
            .onFailure { _ui.update { it.copy(message = str(R.string.vault_err_quick)) } }
    }

    fun disableQuickUnlock() {
        keys.forgetQuickUnlock()
        _ui.update { it.copy(quickUnlock = false) }
    }

    fun lock() = VaultSession.lock()

    // ---- items ----

    private fun work(label: String, block: suspend () -> Unit) {
        if (_ui.value.busy != null) return
        _ui.update { it.copy(busy = label) }
        viewModelScope.launch {
            try {
                block()
            } catch (e: Exception) {
                _ui.update { it.copy(message = str(R.string.vault_err_generic, e.message ?: e.javaClass.simpleName)) }
            } finally {
                _ui.update { it.copy(busy = null) }
            }
        }
    }

    private fun readUri(uri: Uri): Triple<String, String, ByteArray> {
        val cr = getApplication<Application>().contentResolver
        var name = "file"
        cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0)?.takeIf { it.isNotBlank() }?.let { name = it }
        }
        val mime = cr.getType(uri) ?: "application/octet-stream"
        val bytes = cr.openInputStream(uri)?.use { input ->
            val out = java.io.ByteArrayOutputStream()
            val buf = ByteArray(64 * 1024)
            var total = 0
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                total += n
                if (total > MAX_BYTES) throw IllegalStateException(str(R.string.vault_err_large, MAX_BYTES shr 20))
                out.write(buf, 0, n)
            }
            out.toByteArray()
        } ?: throw IllegalStateException("can't read $name")
        return Triple(name.replace('/', '_'), mime, bytes)
    }

    private suspend fun store(name: String, mime: String, bytes: ByteArray, hidden: Boolean = false) {
        val r = repo ?: return
        val cfg = config ?: return
        val key = key() ?: throw IllegalStateException(str(R.string.vault_locked))
        try {
            r.add(key, cfg.kdf, name, mime, bytes, hidden)
        } finally {
            bytes.fill(0)
        }
    }

    fun addUris(uris: List<Uri>) = work(str(R.string.vault_busy_encrypting)) {
        for (u in uris) {
            val (name, mime, bytes) = withContext(Dispatchers.IO) { readUri(u) }
            store(name, mime, bytes)
        }
        refresh()
    }

    fun addNote(title: String, text: String, hidden: Boolean) = work(str(R.string.vault_busy_encrypting)) {
        val name = title.trim().ifEmpty { "note" }.replace('/', '_').let { if ('.' in it) it else "$it.txt" }
        store(name, "text/plain", text.toByteArray(Charsets.UTF_8), hidden)
        refresh()
    }

    /** Camera photo: read, encrypt, then the plaintext file is overwritten and deleted at once. */
    fun addPhoto(file: java.io.File) = work(str(R.string.vault_busy_encrypting)) {
        try {
            val bytes = withContext(Dispatchers.IO) { file.readBytes() }
            val stamp = java.text.SimpleDateFormat("yyyy-MM-dd_HHmmss", java.util.Locale.ROOT).format(java.util.Date())
            store("photo_$stamp.jpg", "image/jpeg", bytes)
        } finally {
            withContext(Dispatchers.IO) { VaultFiles.wipe(file) }
        }
        refresh()
    }

    private fun runPending() {
        val imp = _ui.value.pending ?: return
        _ui.update { it.copy(pending = null) }
        work(str(R.string.vault_busy_encrypting)) {
            val names = mutableListOf<String>()
            for (u in imp.uris) {
                val (name, mime, bytes) = withContext(Dispatchers.IO) { readUri(u) }
                store(name, mime, bytes)
                names += name
            }
            if (imp.uris.isEmpty() && imp.text.isNotBlank()) {
                store("note.txt", "text/plain", imp.text.toByteArray(Charsets.UTF_8))
                names += "note.txt"
            }
            if (imp.tellChat && names.isNotEmpty()) {
                // only the names go to Jarvis, so the conversation knows what happened; never the content
                runCatching { api?.chat(VaultIntent.chatNote(names), UUID.randomUUID().toString()) }
            }
            _ui.update { it.copy(message = str(R.string.vault_saved, names.size), importDone = true) }
        }
    }

    fun open(e: VaultEntry) {
        val r = repo ?: return
        val key = key() ?: return
        work(str(R.string.vault_busy_decrypting)) {
            closeView()
            val bytes = r.open(key, e)
            _view.value = VaultView(e, e.name ?: str(R.string.vault_hidden_item), bytes)
        }
    }

    /** "Save a copy" from the item sheet: decrypt in memory, write through SAF (no temp file), wipe the bytes. */
    fun saveCopy(e: VaultEntry, target: Uri) {
        val r = repo ?: return
        val key = key() ?: return
        work(str(R.string.vault_busy_decrypting)) {
            val bytes = r.open(key, e)
            try {
                withContext(Dispatchers.IO) {
                    getApplication<Application>().contentResolver.openOutputStream(target)?.use { it.write(bytes) }
                }
            } finally {
                bytes.fill(0)
            }
            _ui.update { it.copy(message = str(R.string.vault_exported)) }
        }
    }

    fun closeView() {
        _view.value?.bytes?.fill(0)
        _view.value = null
    }

    fun rename(e: VaultEntry, name: String, hidden: Boolean) {
        val r = repo ?: return
        val key = key() ?: return
        val clean = name.trim().replace('/', '_')
        if (clean.isEmpty()) return
        work(str(R.string.vault_busy_saving)) {
            r.rename(key, e, clean, hidden)
            refresh()
        }
    }

    fun delete(e: VaultEntry) {
        val r = repo ?: return
        work(str(R.string.vault_busy_saving)) {
            r.delete(e)
            refresh()
        }
    }

    fun changePassphrase(old: CharArray, new: CharArray, confirm: CharArray) {
        val r = repo ?: return
        val cfg = config ?: return
        VaultCrypto.passphraseProblem(new, confirm)?.let {
            old.fill(' '); new.fill(' '); confirm.fill(' ')
            return _ui.update { s -> s.copy(message = str(if (it == VaultCrypto.PassProblem.TOO_SHORT) R.string.vault_err_short else R.string.vault_err_mismatch)) }
        }
        confirm.fill(' ')
        work(str(R.string.vault_busy_rewrap)) {
            try {
                val oldKey = r.unlock(cfg, old) ?: run {
                    _ui.update { it.copy(message = str(R.string.vault_err_wrong)) }
                    return@work
                }
                val items = r.index(oldKey, cfg.kdf.salt).second
                val (key, newCfg) = r.changePassphrase(oldKey, items, new) { i, n ->
                    _ui.update { it.copy(busy = str(R.string.vault_busy_rewrap_n, i + 1, n)) }
                }
                oldKey.fill(0)
                config = newCfg
                keys.forgetQuickUnlock()
                VaultSession.unlock(key, newCfg.kdf.salt)
                _ui.update { it.copy(message = str(R.string.vault_pass_changed), quickUnlock = false) }
                refresh()
            } finally {
                old.fill(' '); new.fill(' ')
            }
        }
    }

    companion object {
        const val MAX_BYTES = 24 shl 20
    }
}

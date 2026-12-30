package io.github.jarvis.companion.update

import android.app.Application
import android.content.Context
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.ui.appStrings
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

enum class UpdatePhase { IDLE, DOWNLOADING, INSTALLING, FAILED }

data class UpdateUi(
    val info: UpdateInfo? = null,
    /** "Later" was tapped for this version: no banner; the More row still shows. */
    val hidden: Boolean = false,
    val phase: UpdatePhase = UpdatePhase.IDLE,
    val progress: Float = 0f,
    val message: String? = null,
    val needsPermission: Boolean = false,
)

/** Checks `/app/update` (start/resume, at most every 6 h) and installs the APK through the system installer. */
class UpdateController(
    private val app: Application,
    private val scope: CoroutineScope,
    private val api: () -> Api?,
) {
    private val prefs = app.getSharedPreferences("updates", Context.MODE_PRIVATE)
    private val _state = MutableStateFlow(UpdateUi())
    val state: StateFlow<UpdateUi> = _state

    /** versionCode of the running app (the build has no BuildConfig). */
    private val installedCode: Int = app.packageManager.getPackageInfo(app.packageName, 0).longVersionCode.toInt()

    var notifyEnabled: Boolean
        get() = prefs.getBoolean("notify", false)
        set(v) = prefs.edit().putBoolean("notify", v).apply()

    fun check(force: Boolean = false) {
        val a = api() ?: return
        val now = System.currentTimeMillis()
        if (!force && !UpdateLogic.checkDue(prefs.getLong("last_check", 0), now)) return
        scope.launch {
            val info = runCatching { a.appUpdate() }.getOrElse { return@launch }
            prefs.edit().putLong("last_check", now).apply()
            val newer = info?.takeIf { UpdateLogic.isNewer(it, installedCode) }
            _state.update {
                it.copy(info = newer, hidden = UpdateLogic.hidden(prefs.getInt("later_code", 0), newer), needsPermission = false)
            }
            if (newer != null && notifyEnabled && prefs.getInt("notified_code", 0) < newer.versionCode) {
                prefs.edit().putInt("notified_code", newer.versionCode).apply()
                UpdateNotifier.post(app, newer)
            }
        }
    }

    fun later() {
        val info = _state.value.info ?: return
        prefs.edit().putInt("later_code", info.versionCode).apply()
        _state.update { it.copy(hidden = true) }
    }

    /** Back from the settings: the permission is there now, so the button says "Update" again. */
    fun permissionChecked() {
        if (_state.value.needsPermission && ApkInstaller.canInstall(app)) _state.update { it.copy(needsPermission = false) }
    }

    /** Link of the download page with a one-time code, for a phone that has no Jarvis app yet. */
    suspend fun linkForOtherPhone(): String = (api() ?: error("not paired")).appDownloadLink()

    fun clear() {
        _state.value = UpdateUi()
    }

    fun install() {
        val info = _state.value.info ?: return
        val a = api() ?: return
        if (_state.value.phase == UpdatePhase.DOWNLOADING || _state.value.phase == UpdatePhase.INSTALLING) return
        if (!ApkInstaller.canInstall(app)) {
            _state.update { it.copy(needsPermission = true, message = null) }
            return
        }
        _state.update { it.copy(phase = UpdatePhase.DOWNLOADING, progress = 0f, message = null, needsPermission = false) }
        scope.launch {
            val file = File(app.cacheDir, "update.apk")
            try {
                val sha = a.downloadApk(file) { p -> _state.update { it.copy(progress = p) } }
                if (!UpdateLogic.sha256Matches(info.sha256, sha)) {
                    check(force = true) // most likely the server has a newer app by now
                    error(app.appStrings().get(R.string.upd_checksum))
                }
                if (!withContext(Dispatchers.IO) { ApkInstaller.isOurs(app, file) }) error(app.appStrings().get(R.string.upd_not_ours))
                _state.update { it.copy(phase = UpdatePhase.INSTALLING, progress = 1f) }
                ApkInstaller.install(app, file)
                // the system dialog takes over; the app is replaced when the user confirms
                _state.update { it.copy(phase = UpdatePhase.IDLE) }
            } catch (e: Exception) {
                file.delete()
                _state.update { it.copy(phase = UpdatePhase.FAILED, message = e.message ?: "$e") }
            }
        }
    }
}

package io.github.jarvis.companion.update

import android.app.Application
import android.content.Context
import io.github.jarvis.companion.data.Api
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.File

enum class UpdatePhase { IDLE, DOWNLOADING, INSTALLING, FAILED }

data class UpdateUi(
    val info: UpdateInfo? = null,
    /** Banner hidden for 24 h ("Später"); the More row still shows. */
    val snoozed: Boolean = false,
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
                it.copy(info = newer, snoozed = UpdateLogic.snoozed(prefs.getLong("snooze_until", 0), now), needsPermission = false)
            }
            if (newer != null && notifyEnabled && prefs.getInt("notified_code", 0) < newer.versionCode) {
                prefs.edit().putInt("notified_code", newer.versionCode).apply()
                UpdateNotifier.post(app, newer)
            }
        }
    }

    fun later() {
        prefs.edit().putLong("snooze_until", System.currentTimeMillis() + UpdateLogic.SNOOZE_MS).apply()
        _state.update { it.copy(snoozed = true) }
    }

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
                if (!UpdateLogic.sha256Matches(info.sha256, sha)) error("Checksum mismatch, download discarded")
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

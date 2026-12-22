package io.github.jarvis.companion.capture

import android.app.Application
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.viewModelScope
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.OfflineLogic
import io.github.jarvis.companion.data.UploadJob
import io.github.jarvis.companion.data.UploadQueue
import io.github.jarvis.companion.data.parseStatus
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.share.StagedFile
import io.github.jarvis.companion.ui.AppLocale
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.rememberDocScanner
import io.github.jarvis.companion.widget.SheetFrame
import io.github.jarvis.companion.widget.TalkButton
import io.github.jarvis.companion.widget.goToTab
import io.github.jarvis.companion.widget.redrawPlaced
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

internal fun pendingScan(ctx: Context) = PendingScan(File(ctx.filesDir, "scan-pending"))

/** What the scan sheet keeps across a rotation. The photos themselves are files, the sending is the upload queue's job. */
class ScanModel(app: Application) : AndroidViewModel(app) {
    private val pending = pendingScan(app)
    var pages by mutableStateOf(pending.pages())
        private set
    var step by mutableStateOf(ScanLogic.start(Uploader.api(app) != null, pages.size))
        private set

    /** The scanner should open now (consumed by the screen). */
    var wantCamera by mutableStateOf(false)

    /** Queueing failed; the photo is still here. */
    var notQueued by mutableStateOf(false)
        private set

    /** The app page that goes on with this scan, once it was sent. */
    var page = ""
        private set
    private var busy = false

    fun taken(files: List<File>) {
        viewModelScope.launch {
            val ok = withContext(Dispatchers.IO) { runCatching { pending.keep(files, System.currentTimeMillis()) }.isSuccess }
            changed()
            step = if (ok) ScanStep.ASK else ScanStep.NOT_KEPT
        }
    }

    /** "Delete photo" and "New photo". */
    fun drop(again: Boolean) {
        viewModelScope.launch {
            withContext(Dispatchers.IO) { pending.clear() }
            changed()
            step = ScanStep.CAMERA
            wantCamera = again
        }
    }

    fun retake() {
        step = ScanStep.CAMERA
        wantCamera = true
    }

    fun send(kind: ScanKind) {
        if (busy || pages.isEmpty()) return
        busy = true
        notQueued = false
        val ctx = getApplication<Application>()
        viewModelScope.launch {
            val job = withContext(Dispatchers.IO) { runCatching { queue(ctx, kind) }.getOrNull() }
            busy = false
            if (job == null) {
                notQueued = true
                return@launch
            }
            changed()
            step = ScanStep.SENDING
            follow(ctx, job.id)
        }
    }

    /** Hands the photos to the durable upload queue; our own copy goes only once the queue has them. */
    private fun queue(ctx: Context, kind: ScanKind): UploadJob {
        val features = OfflineCache(File(ctx.filesDir, "offline_cache.json")).getJson("status")?.let { runCatching { parseStatus(it).features }.getOrNull() }
        val up = ScanLogic.upload(kind, features?.get("paperwork"))
        page = ScanLogic.page(up)
        val name = if (kind == ScanKind.RECEIPT) "receipt" else "letter"
        val files = pages.mapIndexed { i, f -> StagedFile(f, "$name-${i + 1}.jpg", "image/jpeg", f.length()) }
        return UploadQueue.get(ctx).enqueue(up.kind, files, up.text).also { pending.clear() }
    }

    private suspend fun follow(ctx: Context, id: String) {
        var away = false
        viewModelScope.launch {
            try {
                Uploader.api(ctx)?.statusJson()
            } catch (e: Exception) {
                away = OfflineLogic.isOffline(e)
            }
        }
        while (true) {
            step = ScanLogic.after(UploadQueue.get(ctx).index.get(id), away)
            if (step == ScanStep.DONE || step == ScanStep.REFUSED) return
            delay(300)
        }
    }

    private suspend fun changed() {
        pages = withContext(Dispatchers.IO) { pending.pages() }
        runCatching { ScanWidget().redrawPlaced(getApplication()) }
    }
}

/**
 * "Scan" over the home screen: the camera opens at once, then "Receipt" or "Letter" sends the photo into the flow that
 * exists for it. In its own task and never over the lock screen. A photo that is not sorted yet stays on the phone and
 * is the first thing the next tap shows.
 */
class ScanActivity : ComponentActivity() {
    private val vm: ScanModel by viewModels()
    private var again = false
    private var cancelled = false
    private var deciding: Job? = null

    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(AppLocale.wrap(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val clear = android.graphics.Color.TRANSPARENT
        enableEdgeToEdge(SystemBarStyle.dark(clear), SystemBarStyle.dark(clear))
        if (savedInstanceState == null && vm.step == ScanStep.CAMERA) vm.wantCamera = true
        setContent {
            CompanionTheme {
                val camera = rememberDocScanner(pdf = false, onCancel = { cancelled = true; decide() }) { vm.taken(it) }
                LaunchedEffect(vm.wantCamera) {
                    if (vm.wantCamera) {
                        vm.wantCamera = false
                        camera()
                    }
                }
                LaunchedEffect(vm.step) { if (vm.step == ScanStep.DONE) goOn() }
                ScanSheet(vm, onOpenApp = { startActivity(goToTab(this, "jarvis")); finish() }, onDelete = { vm.drop(again = false); finish() }, onClose = ::finish)
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        again = true
        decide()
    }

    /**
     * Another tap on the widget while the scanner was left open: Android closes that scanner ("cancelled") and hands us
     * the tap, in either order. The tap wins; only a real cancel closes the sheet.
     */
    private fun decide() {
        deciding?.cancel()
        deciding = lifecycleScope.launch {
            delay(250)
            if (vm.step == ScanStep.CAMERA) {
                if (again) vm.wantCamera = true else if (cancelled) finish()
            }
            again = false
            cancelled = false
        }
    }

    override fun onStop() {
        // home, lock or another app: nothing is lost, the photo waits (or is already in the queue)
        if (!isChangingConfigurations && !isFinishing && vm.step != ScanStep.CAMERA) finish()
        super.onStop()
    }

    private fun goOn() {
        startActivity(goToTab(this, vm.page))
        finish()
    }

    companion object {
        fun intent(ctx: Context): Intent = Intent(ctx, ScanActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
}

@Composable
private fun ScanSheet(vm: ScanModel, onOpenApp: () -> Unit, onDelete: () -> Unit, onClose: () -> Unit) {
    var slow by remember { mutableStateOf(false) }
    LaunchedEffect(vm.step) {
        slow = false
        delay(1_500)
        slow = true
    }
    // the scanner covers this screen; the sheet only shows up when it does not come
    if (vm.step == ScanStep.CAMERA && !slow) return
    val title = when (vm.step) {
        ScanStep.ASK -> R.string.scan_which
        ScanStep.SENDING, ScanStep.DONE -> R.string.talk_sending
        ScanStep.WAITING -> R.string.scan_waiting
        ScanStep.REFUSED, ScanStep.NOT_KEPT -> R.string.talk_problem
        ScanStep.CAMERA, ScanStep.UNPAIRED -> R.string.w_scan
    }
    SheetFrame(stringResource(title), onClose, warn = vm.step == ScanStep.REFUSED || vm.step == ScanStep.NOT_KEPT) {
        Column(
            Modifier.weight(1f, fill = false).fillMaxWidth().padding(end = 8.dp, top = 4.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            when (vm.step) {
                ScanStep.UNPAIRED -> {
                    Body(stringResource(R.string.talk_err_unpaired))
                    TalkButton(stringResource(R.string.talk_open_app), strong = true, onClick = onOpenApp)
                }
                ScanStep.CAMERA -> TalkButton(stringResource(R.string.scan_open_camera), strong = true) { vm.retake() }
                ScanStep.ASK -> Ask(vm, onDelete)
                ScanStep.SENDING, ScanStep.DONE -> Body(stringResource(R.string.scan_sending_sub))
                ScanStep.WAITING -> Body(stringResource(R.string.scan_waiting_sub))
                ScanStep.REFUSED -> {
                    Body(stringResource(R.string.scan_refused))
                    TalkButton(stringResource(R.string.talk_open_app), strong = true, onClick = onOpenApp)
                }
                ScanStep.NOT_KEPT -> {
                    Body(stringResource(R.string.scan_not_kept))
                    TalkButton(stringResource(R.string.scan_open_camera), strong = true) { vm.retake() }
                }
            }
        }
    }
}

@Composable
private fun Body(text: String) = Text(text, style = MaterialTheme.typography.bodyLarge, color = Jarvis.Text)

@Composable
private fun Ask(vm: ScanModel, onDelete: () -> Unit) {
    val first = vm.pages.firstOrNull()
    val picture by produceState<ImageBitmap?>(null, first) { value = first?.let { withContext(Dispatchers.IO) { thumbnail(it) } } }
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
        picture?.let { Image(it, stringResource(R.string.scan_photo), Modifier.heightIn(max = 140.dp).clip(RoundedCornerShape(12.dp))) }
        Text(
            if (vm.pages.size > 1) stringResource(R.string.paper_pages, vm.pages.size) + ". " + stringResource(R.string.scan_kept) else stringResource(R.string.scan_kept),
            style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
        )
    }
    if (vm.notQueued) Text(stringResource(R.string.scan_not_queued), style = MaterialTheme.typography.bodyLarge, color = Jarvis.Warn)
    Choice(stringResource(R.string.scan_receipt), stringResource(R.string.scan_receipt_sub)) { vm.send(ScanKind.RECEIPT) }
    Choice(stringResource(R.string.scan_letter), stringResource(R.string.scan_letter_sub)) { vm.send(ScanKind.LETTER) }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        TalkButton(stringResource(R.string.scan_new_photo)) { vm.drop(again = true) }
        TalkButton(stringResource(R.string.scan_delete), onClick = onDelete)
    }
}

@Composable
private fun Choice(title: String, sub: String, onClick: () -> Unit) {
    val shape = RoundedCornerShape(20.dp)
    Column(
        Modifier.fillMaxWidth().heightIn(min = 76.dp).clip(shape).background(Jarvis.SurfaceStrong, shape).border(1.dp, Jarvis.Border, shape)
            .clickable(role = Role.Button, onClick = onClick).padding(horizontal = 18.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Text(title, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
        Text(sub, style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted)
    }
}

private fun thumbnail(f: File): ImageBitmap? {
    val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeFile(f.path, size)
    var sample = 1
    while (maxOf(size.outWidth, size.outHeight) / sample > 800) sample *= 2
    return BitmapFactory.decodeFile(f.path, BitmapFactory.Options().apply { inSampleSize = sample })?.asImageBitmap()
}

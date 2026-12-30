package io.github.jarvis.companion.vault

import android.app.Activity
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.WindowManager
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import io.github.jarvis.companion.share.ShareParser
import io.github.jarvis.companion.ui.CompanionTheme
import java.io.File

/** Camera photos for the vault: a private cache folder, overwritten + deleted right after encryption. */
object VaultFiles {
    fun dir(ctx: Context) = File(ctx.cacheDir, "vault-cam").apply { mkdirs() }

    fun newPhoto(ctx: Context) = File(dir(ctx), "cam-${System.nanoTime()}.jpg")

    fun wipe(f: File) {
        runCatching {
            if (f.exists()) f.outputStream().use { out -> val z = ByteArray(8192); var left = f.length(); while (left > 0) { val n = minOf(left, z.size.toLong()).toInt(); out.write(z, 0, n); left -= n } }
        }
        f.delete()
    }

    /** Whether a photo still waiting for the camera must go: the vault can not encrypt it any more. */
    fun mustWipe(phase: VaultPhase): Boolean = phase == VaultPhase.LOCKED || phase == VaultPhase.SETUP || phase == VaultPhase.NOT_PAIRED

    /** Leftovers of a crash mid-photo. */
    fun sweep(ctx: Context) = dir(ctx).listFiles()?.forEach(::wipe)
}

/**
 * The vault screens in their own activity: FLAG_SECURE (no screenshots, blank in Recents), auto-lock 2 minutes after
 * leaving, and the "Jarvis Vault" share target (files shared here are encrypted on the phone; never uploaded plain).
 */
class VaultActivity : ComponentActivity() {
    private val vm: VaultViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        if (savedInstanceState == null) { // not when the phone was turned: the camera may be about to hand over a photo
            VaultFiles.sweep(this)
            handle(intent)
        }
        setContent { CompanionTheme { VaultScreen(vm, this, onDone = { finish() }) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    override fun onStart() {
        super.onStart()
        VaultSession.backOnScreen()
    }

    override fun onDestroy() {
        if (isFinishing) VaultFiles.sweep(this) // nothing plain stays behind
        super.onDestroy()
    }

    override fun onStop() {
        super.onStop()
        if (!isChangingConfigurations) VaultSession.leftScreen()
    }

    private fun handle(intent: Intent?) {
        intent ?: return
        val uris = mutableListOf<Uri>()
        var text = ""
        when (intent.action) {
            Intent.ACTION_SEND -> {
                intent.streamUri()?.let(uris::add)
                if (uris.isEmpty()) text = intent.getStringExtra(Intent.EXTRA_TEXT).orEmpty()
            }
            Intent.ACTION_SEND_MULTIPLE -> intent.streamUris().let(uris::addAll)
            ACTION_IMPORT -> {
                intent.clipData?.let { c -> (0 until c.itemCount).mapNotNullTo(uris) { c.getItemAt(it).uri } }
                text = intent.getStringExtra(Intent.EXTRA_TEXT).orEmpty()
            }
            else -> return
        }
        if (uris.isEmpty() && text.isBlank()) return
        vm.queueImport(VaultImport(uris.take(ShareParser.MAX_FILES), text, intent.getBooleanExtra(EXTRA_TELL_CHAT, false)))
    }

    @Suppress("DEPRECATION")
    private fun Intent.streamUri(): Uri? =
        if (android.os.Build.VERSION.SDK_INT >= 33) getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java) else getParcelableExtra(Intent.EXTRA_STREAM)

    @Suppress("DEPRECATION")
    private fun Intent.streamUris(): List<Uri> =
        (if (android.os.Build.VERSION.SDK_INT >= 33) getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java) else getParcelableArrayListExtra(Intent.EXTRA_STREAM)).orEmpty()

    companion object {
        const val ACTION_IMPORT = "io.github.jarvis.companion.vault.IMPORT"
        const val EXTRA_TELL_CHAT = "tell_chat"

        fun open(ctx: Context) {
            ctx.startActivity(Intent(ctx, VaultActivity::class.java).apply { if (ctx !is Activity) addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) })
        }

        /**
         * Chat attach "🔒 To vault" (or a vault phrase in the note): the files go to the vault screen, which unlocks
         * first if needed, encrypts here and tells the chat only the names.
         */
        fun import(ctx: Context, uris: List<String>, text: String = "", tellChat: Boolean = true) {
            val parsed = uris.map(Uri::parse)
            val i = Intent(ctx, VaultActivity::class.java).apply {
                action = ACTION_IMPORT
                putExtra(EXTRA_TELL_CHAT, tellChat)
                putExtra(Intent.EXTRA_TEXT, text)
                if (parsed.isNotEmpty()) {
                    clipData = ClipData.newRawUri("vault", parsed[0]).also { c -> parsed.drop(1).forEach { c.addItem(ClipData.Item(it)) } }
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                if (ctx !is Activity) addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            try {
                ctx.startActivity(i)
            } catch (e: Exception) {
                Toast.makeText(ctx, e.message ?: "Vault not available", Toast.LENGTH_LONG).show()
            }
        }
    }
}

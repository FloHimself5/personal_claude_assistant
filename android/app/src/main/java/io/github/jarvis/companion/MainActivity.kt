package io.github.jarvis.companion

import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import io.github.jarvis.companion.data.PairLink
import io.github.jarvis.companion.notify.Notifier
import io.github.jarvis.companion.notify.NotifyRules
import io.github.jarvis.companion.share.Staging
import io.github.jarvis.companion.ui.AppViewModel
import io.github.jarvis.companion.ui.Launch
import io.github.jarvis.companion.ui.CompanionApp
import io.github.jarvis.companion.ui.CompanionTheme

class MainActivity : ComponentActivity() {
    private val vm: AppViewModel by viewModels()

    /** The language picked in More → Settings → Language, else the phone's (German or English). */
    override fun attachBaseContext(newBase: android.content.Context) {
        super.attachBaseContext(io.github.jarvis.companion.ui.AppLocale.wrap(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // dark only: light status/navigation bar icons on the navy background
        enableEdgeToEdge(SystemBarStyle.dark(android.graphics.Color.TRANSPARENT), SystemBarStyle.dark(android.graphics.Color.TRANSPARENT))
        // opened from the list of recent apps Android hands over the old intent again: it was carried out long ago
        val again = intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0
        if (savedInstanceState == null && !again) handleIntent(intent)
        io.github.jarvis.companion.widget.WidgetRefresh.all(applicationContext)
        io.github.jarvis.companion.car.DriveMode.init(this)
        setContent { CompanionTheme { androidx.compose.runtime.key(vm.account) { CompanionApp(vm) } } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    override fun onStart() {
        super.onStart()
        io.github.jarvis.companion.notify.AppVisibility.appVisible = true
        io.github.jarvis.companion.notify.Notifier.clearJobs(this)
        vm.resume()
    }

    override fun onStop() {
        io.github.jarvis.companion.notify.AppVisibility.appVisible = false
        vm.pause()
        super.onStop()
    }

    /** Deep links, shares from other apps, and shortcut / tile / widget actions. */
    private fun handleIntent(intent: Intent?) {
        intent?.getStringExtra(Notifier.EXTRA_MESSAGE_ID)?.let {
            // deep link by notice.open: today / learn / money open their screen, the rest (chat, route, task) the chat
            val open = intent.getStringExtra(Notifier.EXTRA_OPEN).orEmpty()
            val inboxId = intent.getStringExtra(Notifier.EXTRA_INBOX_ID).orEmpty()
            val name = inboxId.takeIf { it.isNotBlank() }?.let(io.github.jarvis.companion.data.InboxLogic::link)
                ?: NotifyRules.goToName(NotifyRules.routeOf(open))
                ?: io.github.jarvis.companion.ui.EntryPoints.noticeGoTo(open)
            if (name != null && vm.state.value.paired) vm.goTo(name) else vm.openMessage(it)
            return
        }
        // the leave-by notification: its route card is in the conversation
        if (intent?.getStringExtra(Notifier.EXTRA_OPEN) == "route" && vm.state.value.paired) {
            vm.goTo("jarvis")
            return
        }
        when (intent?.action) {
            Intent.ACTION_VIEW -> {
                val url = intent.dataString.orEmpty()
                if (io.github.jarvis.companion.ui.EntryPoints.parseLink(url) != null) {
                    if (vm.state.value.paired) vm.goTo(io.github.jarvis.companion.ui.OPEN_PREFIX + url.removePrefix(io.github.jarvis.companion.ui.EntryPoints.SCHEME))
                } else {
                    PairLink.parse(url)?.let(vm::pair)
                }
            }
            Intent.ACTION_SEND, Intent.ACTION_SEND_MULTIPLE -> {
                if (!vm.state.value.paired) {
                    Toast.makeText(this, R.string.pair_first, Toast.LENGTH_LONG).show()
                    return
                }
                val req = Staging.parse(intent)
                if (req == null) Toast.makeText(this, R.string.share_nothing, Toast.LENGTH_LONG).show() else vm.startShare(req)
            }
            ACTION_ASK -> intent.getStringExtra(EXTRA_PREFILL)?.takeIf { it.isNotBlank() && vm.state.value.paired }
                ?.let(vm::prefill) ?: vm.launch(Launch.KEYBOARD)
            // the system's assist gesture (long-press power) when the activity, not the voice session, is used
            Intent.ACTION_ASSIST, Intent.ACTION_VOICE_COMMAND -> vm.launch(Launch.VOICE)
            ACTION_VOICE -> vm.launch(Launch.VOICE)
            ACTION_DRIVE -> io.github.jarvis.companion.car.DriveMode.screen = true
            ACTION_MEMO -> vm.launch(Launch.MEMO)
            ACTION_PHOTO -> vm.launch(Launch.PHOTO)
            ACTION_GOTO -> intent.getStringExtra(EXTRA_TAB)?.takeIf { vm.state.value.paired }?.let(vm::goTo)
            ACTION_SAY -> intent.getStringExtra(EXTRA_SAY)?.takeIf { it.isNotBlank() && vm.state.value.paired }?.let {
                vm.send(it)
                vm.launch(Launch.CHAT)
            }
        }
        // consumed: don't replay on configuration changes
        intent?.action = null
    }

    companion object {
        const val ACTION_ASK = "io.github.jarvis.companion.action.ASK"
        const val ACTION_VOICE = "io.github.jarvis.companion.action.VOICE"
        const val ACTION_MEMO = "io.github.jarvis.companion.action.VOICE_MEMO"
        const val ACTION_PHOTO = "io.github.jarvis.companion.action.PHOTO"
        const val ACTION_DRIVE = "io.github.jarvis.companion.action.DRIVE"
        const val ACTION_SAY = "io.github.jarvis.companion.action.SAY"
        const val EXTRA_SAY = "say"

        /** With [ACTION_ASK]: text the composer starts with (keyboard up). */
        const val EXTRA_PREFILL = "prefill"

        /** Opens a tab from a widget: [EXTRA_TAB] is `today`, `home` or `shopping` (More → Kitchen). */
        const val ACTION_GOTO = "io.github.jarvis.companion.action.GOTO"
        const val EXTRA_TAB = "tab"
    }
}

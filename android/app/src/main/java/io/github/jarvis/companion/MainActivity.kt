package io.github.jarvis.companion

import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import io.github.jarvis.companion.data.PairLink
import io.github.jarvis.companion.notify.Notifier
import io.github.jarvis.companion.ui.AppViewModel
import io.github.jarvis.companion.ui.CompanionApp
import io.github.jarvis.companion.ui.CompanionTheme

class MainActivity : ComponentActivity() {
    private val vm: AppViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) handleIntent(intent)
        setContent { CompanionTheme { CompanionApp(vm) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    override fun onStart() {
        super.onStart()
        vm.resume()
    }

    override fun onStop() {
        vm.pause()
        super.onStop()
    }

    /** `jarvis://pair?…` deep links and text shared from other apps. */
    private fun handleIntent(intent: Intent?) {
        intent?.getStringExtra(Notifier.EXTRA_MESSAGE_ID)?.let {
            vm.openMessage(it)
            return
        }
        when (intent?.action) {
            Intent.ACTION_VIEW -> intent.dataString?.let(PairLink::parse)?.let(vm::pair)
            Intent.ACTION_SEND -> {
                if (intent.type?.startsWith("text/") != true) {
                    Toast.makeText(this, R.string.share_files_later, Toast.LENGTH_LONG).show()
                    return
                }
                val text = listOfNotNull(
                    intent.getStringExtra(Intent.EXTRA_SUBJECT),
                    intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString(),
                ).distinct().joinToString("\n")
                if (!vm.state.value.paired) {
                    Toast.makeText(this, R.string.pair_first, Toast.LENGTH_LONG).show()
                } else if (text.isNotBlank()) {
                    vm.send(text)
                    Toast.makeText(this, R.string.shared_sent, Toast.LENGTH_SHORT).show()
                }
            }
        }
    }
}

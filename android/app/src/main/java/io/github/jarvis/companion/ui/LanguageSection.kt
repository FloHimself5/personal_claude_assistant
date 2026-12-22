package io.github.jarvis.companion.ui

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.voice.BiasingWords

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

/** More → Settings → Language: English or Deutsch (the phone's until one is picked); also tells the server for its notification texts. */
@Composable
fun LanguageSection(vm: AppViewModel) {
    val ctx = LocalContext.current
    val current = AppLocale.current(ctx)
    GlassCard(Modifier.fillMaxWidth(), padding = 4.dp) {
        androidx.compose.foundation.layout.Column {
            listOf(AppLanguage.EN to R.string.lang_en, AppLanguage.DE to R.string.lang_de).forEach { (tag, label) ->
                Row(
                    Modifier.fillMaxWidth().clickable(enabled = tag != current) {
                        ctx.findActivity()?.let { act -> AppLocale.set(act, tag); vm.syncLanguage() }
                    }.padding(horizontal = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    RadioButton(selected = tag == current, onClick = null)
                    Text(stringResource(label), Modifier.padding(12.dp), color = Jarvis.Text, style = MaterialTheme.typography.bodyLarge)
                }
            }
        }
    }
    Text(stringResource(R.string.lang_note), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    var words by remember { mutableStateOf(BiasingWords.setting(ctx)) }
    OutlinedTextField(
        value = words,
        onValueChange = { words = it; BiasingWords.save(ctx, it) },
        label = { Text(stringResource(R.string.voice_bias_label)) },
        modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
    )
    Text(stringResource(R.string.voice_bias_note), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
}

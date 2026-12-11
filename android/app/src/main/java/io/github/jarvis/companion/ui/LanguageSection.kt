package io.github.jarvis.companion.ui

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

/** More → Settings → Language: English (default) or Deutsch; also tells the server for its notification texts. */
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
}

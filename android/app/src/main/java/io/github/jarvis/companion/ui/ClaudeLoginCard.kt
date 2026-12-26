package io.github.jarvis.companion.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.ClaudeLogin
import io.github.jarvis.companion.data.ClaudeLoginLogic
import androidx.compose.ui.graphics.Color
import io.github.jarvis.companion.ui.kit.TextField

/**
 * Server page, admin only (R09): "Claude: logged in (subscription) · checked 14:05", Check now, and the
 * login from the phone: open the sign-in page, paste the code back; or paste a `claude setup-token` token.
 */
@Composable
fun ClaudeLoginCard(ui: ServerUi, server: ServerController) {
    val c = ui.claude ?: return
    val ctx = LocalContext.current
    var code by remember { mutableStateOf("") }
    var token by remember { mutableStateOf("") }
    var tokenOpen by rememberSaveable { mutableStateOf(false) }
    var localError by remember { mutableStateOf<String?>(null) }
    val apiKeyMsg = stringResource(R.string.cl_api_key_refused)
    GlassCard(Modifier.fillMaxWidth(), tone = if (c.needsLogin) Jarvis.Warn else Color.Unspecified) {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(R.string.cl_title), style = MaterialTheme.typography.titleSmall, color = Jarvis.Text)
            Text(statusLine(c), style = MaterialTheme.typography.bodySmall, color = if (c.loggedIn == true && !c.needsLogin) Jarvis.Ok else Jarvis.Warn)
            if (c.method == "api_key") Text(stringResource(R.string.cl_api_key_in_use), style = MaterialTheme.typography.bodySmall, color = Jarvis.Warn)
            if (c.waitingForCode) {
                Text(stringResource(R.string.cl_steps), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                Pill(stringResource(R.string.cl_open_signin), strong = true) {
                    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(c.url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                }
                TextField(code, { code = it }, label = { Text(stringResource(R.string.cl_code)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill(stringResource(R.string.cl_send_code), strong = true, enabled = code.isNotBlank() && !ui.claudeBusy) {
                        val sent = ClaudeLoginLogic.clean(code)
                        code = ""
                        server.claude { it.claudeLoginCode(sent) }
                    }
                    Pill(stringResource(R.string.cancel), enabled = !ui.claudeBusy) { server.claude { it.claudeLoginCancel() } }
                }
            } else {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill(stringResource(R.string.cl_login), strong = c.needsLogin, enabled = !ui.claudeBusy) { server.claude { it.claudeLoginStart() } }
                    Pill(stringResource(R.string.cl_check), enabled = !ui.claudeBusy) { server.claude { it.claudeCheck() } }
                }
            }
            if (ui.claudeBusy) Text(stringResource(R.string.cl_working), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            if (c.flowState == "done") Text(stringResource(R.string.cl_done), style = MaterialTheme.typography.bodySmall, color = Jarvis.Ok)
            (localError ?: ui.claudeError ?: c.error.ifBlank { null })?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = Jarvis.Warn) }
            Pill(stringResource(if (tokenOpen) R.string.cl_token_hide else R.string.cl_token_show)) { tokenOpen = !tokenOpen }
            if (tokenOpen) {
                Text(stringResource(R.string.cl_token_help), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
                TextField(
                    token, { token = it; localError = null }, label = { Text(stringResource(R.string.cl_token)) }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth(),
                )
                Pill(stringResource(R.string.cl_token_save), enabled = token.isNotBlank() && !ui.claudeBusy) {
                    if (ClaudeLoginLogic.isApiKey(token)) {
                        localError = apiKeyMsg
                    } else {
                        val sent = ClaudeLoginLogic.clean(token)
                        token = ""
                        server.claude { it.claudeToken(sent) }
                    }
                }
                if (c.tokenStored) Text(stringResource(R.string.cl_token_stored), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
            }
        }
    }
}

@Composable
private fun statusLine(c: ClaudeLogin): String {
    val at = c.checkedHhMm
    if (at.isEmpty()) return stringResource(R.string.cl_not_checked)
    return when (c.loggedIn) {
        true -> stringResource(
            R.string.cl_line_in,
            stringResource(
                when (c.method) {
                    "token" -> R.string.cl_m_token
                    "api_key" -> R.string.cl_m_api_key
                    else -> R.string.cl_m_subscription
                },
            ),
            at,
        )
        false -> stringResource(R.string.cl_line_out, at)
        null -> stringResource(R.string.cl_line_unknown, at)
    }
}

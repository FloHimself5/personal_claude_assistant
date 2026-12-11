package io.github.jarvis.companion.ui

import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebStorage
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.foundation.layout.size
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.jarvis.companion.R
import io.github.jarvis.companion.connections.ConnStatus
import io.github.jarvis.companion.connections.LidlLogic
import kotlinx.coroutines.launch

/** Connections → Accounts → Lidl Plus: status, in-app login, disconnect (which deletes the receipts). */
@Composable
fun LidlSheet(vm: AppViewModel, ui: ConnUi, st: ConnStatus?) {
    val scope = rememberCoroutineScope()
    var risk by remember { mutableStateOf(false) }
    var login by remember { mutableStateOf<Pair<String, String>?>(null) } // auth_url to state
    val on = st?.state == "on"
    Text(
        stringResource(if (on) R.string.cs_lidl_connected else R.string.cs_lidl_intro),
        style = MaterialTheme.typography.bodyMedium, color = Jarvis.TextMuted,
    )
    // the same Lidl account on another Jarvis: the server's warning (the later instance skips its sync)
    st?.settings?.optString("warning")?.takeIf { it.isNotBlank() }?.let {
        Text(it, style = MaterialTheme.typography.bodyMedium, color = Jarvis.Warn, modifier = Modifier.padding(vertical = 4.dp))
    }
    st?.lastSync?.let {
        MonoLabel(stringResource(R.string.cs_lidl_last_sync))
        Text(it, style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text)
    }
    LastSent(st)
    Row(horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(10.dp), modifier = Modifier.padding(top = 8.dp)) {
        Pill(stringResource(if (on) R.string.cs_lidl_reconnect else R.string.cs_lidl_connect), strong = true, enabled = !ui.busy) { risk = true }
        if (on) Pill(stringResource(R.string.cs_lidl_sync_now), enabled = !ui.lidlSyncing && !ui.busy) { vm.connections.lidlSync() }
        val review = st?.settings?.optInt("review") ?: 0
        if (on && review > 0) Pill(stringResource(R.string.cs_lidl_review_btn, review)) { vm.connections.lidlReviewOpen() }
        if (on) Pill(stringResource(R.string.cs_disconnect)) { vm.connections.disconnect("lidl") {} }
    }
    if (ui.lidlSyncing) CircularProgressIndicator(Modifier.padding(top = 8.dp).size(20.dp), strokeWidth = 2.dp, color = Jarvis.Accent)
    ui.lidlResult?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = Jarvis.Text, modifier = Modifier.padding(top = 6.dp)) }
    if (on) Text(stringResource(R.string.cs_lidl_disconnect_note), style = MaterialTheme.typography.bodySmall, color = Jarvis.TextMuted)
    if (risk) {
        AlertDialog(
            onDismissRequest = { risk = false },
            title = { Text(stringResource(R.string.cs_lidl_risk_title)) },
            text = { Text(stringResource(R.string.cs_lidl_risk)) },
            confirmButton = {
                TextButton(onClick = {
                    risk = false
                    scope.launch { vm.connections.lidlStart { url, state -> if (LidlLogic.canOpen(url)) login = url to state } }
                }) { Text(stringResource(R.string.cs_lidl_continue)) }
            },
            dismissButton = { TextButton(onClick = { risk = false }) { Text(stringResource(R.string.cs_later)) } },
        )
    }
    ui.lidlReview?.let { items -> LidlReviewDialog(items, vm) }
    login?.let { (url, state) ->
        LidlLoginDialog(url, onCallback = { full -> login = null; vm.connections.lidlFinish(state, full) }, onClose = { login = null })
    }
}

/** Clears everything the login page stored, so no Lidl session stays in the app after finishing. */
private fun clearWebData() {
    CookieManager.getInstance().removeAllCookies(null)
    CookieManager.getInstance().flush()
    WebStorage.getInstance().deleteAllData()
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun LidlLoginDialog(authUrl: String, onCallback: (String) -> Unit, onClose: () -> Unit) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var loading by remember { mutableStateOf(true) }
    val web = remember(authUrl) {
        WebView(ctx).apply {
            settings.javaScriptEnabled = true
            // the Lidl sign-in page is a script app: without DOM storage it renders blank
            settings.domStorageEnabled = true
            settings.databaseEnabled = true
            settings.loadWithOverviewMode = true
            settings.useWideViewPort = true
            // Lidl's sign-in page shows only its skip link to embedded views: present as the normal mobile browser
            settings.userAgentString = settings.userAgentString.replace("; wv", "").replace(Regex(" Version/[0-9.]+"), "")
            layoutParams = android.view.ViewGroup.LayoutParams(
                android.view.ViewGroup.LayoutParams.MATCH_PARENT, android.view.ViewGroup.LayoutParams.MATCH_PARENT,
            )
            setBackgroundColor(android.graphics.Color.WHITE)
            CookieManager.getInstance().setAcceptCookie(true)
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.allowFileAccessFromFileURLs = false
            settings.allowUniversalAccessFromFileURLs = false
            settings.setSupportMultipleWindows(false)
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
                    when (LidlLogic.action(request.url.toString())) {
                        LidlLogic.Action.CALLBACK -> { onCallback(request.url.toString()); true }
                        LidlLogic.Action.LOAD -> false
                        LidlLogic.Action.BLOCK -> true
                    }

                override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) { loading = true }
                override fun onPageFinished(view: WebView, url: String?) { loading = false }
            }
            loadUrl(authUrl)
        }
    }
    androidx.compose.runtime.DisposableEffect(web) {
        onDispose {
            web.stopLoading()
            web.destroy()
            clearWebData()
        }
    }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().background(Jarvis.BgBottom)) {
            Column(Modifier.fillMaxSize().statusBarsPadding()) {
                Row(Modifier.padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.conn_lidl_title), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, color = Jarvis.Text)
                    IconButton(onClick = onClose) { Icon(Icons.Default.Close, stringResource(R.string.ui_close_map), tint = Jarvis.Text) }
                }
                Box(Modifier.weight(1f).fillMaxSize()) {
                    AndroidView(factory = { web }, modifier = Modifier.fillMaxSize())
                    if (loading) Text(stringResource(R.string.cs_lidl_loading), Modifier.align(Alignment.TopCenter).padding(8.dp), color = Jarvis.TextMuted)
                }
            }
        }
    }
}

/** Map each unmatched receipt name to a stock product (tap a suggestion), add it as new, or ignore it. */
@Composable
private fun LidlReviewDialog(items: List<LidlReviewItem>, vm: AppViewModel) {
    val bulk = items.filter { it.strong != null }
    var confirmBulk by androidx.compose.runtime.saveable.rememberSaveable { androidx.compose.runtime.mutableStateOf(false) }
    if (confirmBulk && bulk.isNotEmpty()) AlertDialog(
        onDismissRequest = { confirmBulk = false },
        title = { Text(stringResource(R.string.cs_lidl_map_all_title, bulk.size)) },
        text = { Text(bulk.joinToString("\n") { "${it.name} → ${it.strong}" }, color = Jarvis.Text) },
        confirmButton = { TextButton(onClick = { confirmBulk = false; vm.connections.lidlMapAll() }) { Text(stringResource(R.string.cs_lidl_map_all_ok)) } },
        dismissButton = { TextButton(onClick = { confirmBulk = false }) { Text(stringResource(R.string.cancel)) } },
    )
    AlertDialog(
        onDismissRequest = { vm.connections.lidlReviewClose() },
        title = { Text(stringResource(R.string.cs_lidl_review_title)) },
        confirmButton = { TextButton(onClick = { vm.connections.lidlReviewClose() }) { Text(stringResource(R.string.cs_lidl_review_done)) } },
        text = {
            if (items.isEmpty()) Text(stringResource(R.string.cs_lidl_review_empty), color = Jarvis.TextMuted)
            else androidx.compose.foundation.lazy.LazyColumn {
                if (bulk.isNotEmpty()) item {
                    Pill(stringResource(R.string.cs_lidl_map_all, bulk.size), strong = true) { confirmBulk = true }
                    androidx.compose.foundation.layout.Spacer(Modifier.height(10.dp))
                }
                items(items.size) { i ->
                    val it = items[i]
                    Column(Modifier.padding(bottom = 12.dp)) {
                        Text(if (it.count > 1) "${it.name} ×${it.count}" else it.name, color = Jarvis.Text, style = MaterialTheme.typography.titleSmall)
                        androidx.compose.foundation.layout.FlowRow(horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(6.dp)) {
                            it.suggestions.forEach { s -> Pill(s) { vm.connections.lidlResolve(it, "map", s) } }
                            if (it.clean.isNotBlank()) Pill(stringResource(R.string.cs_lidl_review_new, it.clean), strong = true) { vm.connections.lidlResolve(it, "new", it.clean) }
                            Pill(stringResource(R.string.cs_lidl_review_ignore)) { vm.connections.lidlResolve(it, "ignore", "") }
                        }
                    }
                }
            }
        },
    )
}

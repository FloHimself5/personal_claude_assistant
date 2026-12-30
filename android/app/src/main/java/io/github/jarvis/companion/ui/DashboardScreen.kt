package io.github.jarvis.companion.ui

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.URLUtil
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.AssistChip
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import io.github.jarvis.companion.ui.kit.Card
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import io.github.jarvis.companion.R
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.AuthDecision
import io.github.jarvis.companion.data.AuthGuard
import io.github.jarvis.companion.data.DashboardLinks
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import io.github.jarvis.companion.ui.kit.Button

private const val COOKIE = "dashboard_token="
/** User-Agent marker the server looks for (dashboard/app.py `APP_UA`) to hide its web nav. */
private const val UA_MARKER = "JarvisCompanion"

private fun appVersion(ctx: Context): String =
    runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull() ?: "0"

/**
 * The dashboard WebView plus its pull-to-refresh wrapper. Created once per paired server and kept while the
 * app runs, so switching tabs doesn't reload it. Only the server's origin loads inside; everything else
 * opens in the system browser. No JavaScript interfaces, no file access, no mixed content.
 */
class DashboardHost(private val context: Context, val base: String) {
    val web = WebView(context)
    val refresh = SwipeRefreshLayout(context)
    var canGoBack by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    /** Silent re-sign-in gave up (too many in a short time): show a "Sign in again" button. */
    var signedOut by mutableStateOf(false)
    /** Fetches a one-time login URL landing on `next` and loads it (set by [rememberDashboardHost]). */
    var login: (next: String) -> Unit = {}
    /** A server download (library file, report, PDF): opened in the in-app viewer (url, name, mime, cookie). */
    var onFile: (url: String, name: String, mime: String?, cookie: String?) -> Unit = { _, _, _, _ -> }
    private var started = false
    private val guard = AuthGuard()
    private var clearHistoryAfterLogin = false

    init {
        configure()
        refresh.addView(web, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        refresh.setOnRefreshListener {
            error = null
            if (web.url == null) start(force = true) else web.reload()
        }
    }

    @SuppressLint("SetJavaScriptEnabled") // the dashboard needs JS (HTMX); only our own origin is loaded
    private fun configure() {
        with(web.settings) {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            setGeolocationEnabled(false)
            // lets the server hide its own nav bar (the app shows quick-link chips instead)
            userAgentString = "$userAgentString $UA_MARKER/${appVersion(context)}"
        }
        CookieManager.getInstance().setAcceptCookie(true)
        web.webViewClient = Client()
        web.setDownloadListener { url, _, disposition, mime, _ -> download(url, disposition, mime) }
    }

    /** First open: go straight to the dashboard when a session cookie exists, else sign in first. */
    fun start(force: Boolean = false) {
        if (started && !force) return
        resumeAt?.let { at -> open(at); return }
        started = true
        val hasCookie = CookieManager.getInstance().getCookie(DashboardLinks.home(base))?.contains(COOKIE) == true
        if (hasCookie && !force) web.loadUrl(DashboardLinks.home(base)) else needLogin("/")
    }

    /** The page to show again after the phone was turned (this view is built anew then). */
    var resumeAt: String? = null
    var onPlace: (String) -> Unit = {}

    /** Open a dashboard page (`/health-data`, `/#h-jobs`, …), signing in first when needed. Opened from outside, Back leaves it: pages of
     *  earlier visits are forgotten. [inside] = a quick tab on the page itself: Back goes to the page before. */
    fun open(path: String, inside: Boolean = false) {
        error = null
        resumeAt = null
        if (!inside) clearHistoryAfterLogin = true
        if (!started) {
            started = true
            val hasCookie = CookieManager.getInstance().getCookie(DashboardLinks.home(base))?.contains(COOKIE) == true
            if (!hasCookie) {
                needLogin(path)
                return
            }
        }
        web.loadUrl(base.trimEnd('/') + path)
    }

    /** "Retry" / "Sign in again": a fresh sign-in for the current page, with a fresh attempt budget. */
    fun retry() {
        error = null
        signedOut = false
        guard.reset()
        needLogin(DashboardLinks.nextPath(base, web.url))
    }

    fun loadLogin(url: String) {
        error = null
        clearHistoryAfterLogin = true
        web.loadUrl(url)
    }

    fun failed(message: String) {
        refresh.isRefreshing = false
        error = message
    }

    /**
     * Session missing or expired (server restart, expiry, 401 on the page or an HTMX panel): sign in again
     * silently and land back on `next`; debounced, max 3 per 5 min, then a "Sign in again" button.
     */
    private fun needLogin(next: String) {
        when (guard.onAuthLoss(SystemClock.elapsedRealtime())) {
            AuthDecision.IGNORE -> Unit
            AuthDecision.SIGN_IN -> login(next)
            AuthDecision.GIVE_UP -> giveUp()
        }
    }

    private fun giveUp() {
        refresh.isRefreshing = false
        signedOut = true
    }

    private fun openExternally(uri: Uri) {
        val scheme = uri.scheme?.lowercase()
        if (scheme !in setOf("http", "https", "mailto", "tel")) return
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(context, context.getString(R.string.ui_no_app_for_link), Toast.LENGTH_SHORT).show()
        }
    }

    /** Server downloads open in the in-app viewer (cached; "Save to Downloads" from there). */
    private fun download(url: String, disposition: String?, mime: String?) {
        if (!DashboardLinks.sameOrigin(base, url)) return
        val generic = mime == null || mime == "application/octet-stream"
        val name = URLUtil.guessFileName(url, disposition, if (generic) null else mime)
        onFile(url, name, if (generic) null else mime, CookieManager.getInstance().getCookie(url))
    }

    fun destroy() {
        CookieManager.getInstance().flush()
        refresh.removeAllViews()
        web.destroy()
    }

    private inner class Client : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val url = request.url.toString()
            if (DashboardLinks.sameOrigin(base, url)) return false
            openExternally(request.url)
            return true
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            val url = request.url.toString()
            if (!AuthGuard.isAuthLoss(base, url, response.statusCode, response.responseHeaders)) return
            if (request.url.path == "/app-login") {
                giveUp() // the one-time login link itself was refused
                return
            }
            // main page or an HTMX/XHR/SSE request: the session is gone → sign in again, back to this page
            val page = if (request.isForMainFrame) url else view.url
            needLogin(DashboardLinks.nextPath(base, page))
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, err: WebResourceError) {
            if (request.isForMainFrame) failed("Can't reach the dashboard: ${err.description}")
        }

        override fun onPageFinished(view: WebView, url: String?) {
            refresh.isRefreshing = false
            if (url != null && DashboardLinks.sameOrigin(base, url)) {
                // the server's sign-in page (e.g. served from cache or without a 401 callback) → sign in again
                view.evaluateJavascript(AuthGuard.MARKER_JS) { result ->
                    if (AuthGuard.isSignInMarker(result) && Uri.parse(url).path != "/app-login") {
                        needLogin(DashboardLinks.nextPath(base, url))
                    }
                }
            }
            if (clearHistoryAfterLogin && url != null && !url.contains("/app-login")) {
                clearHistoryAfterLogin = false
                view.clearHistory()
            }
            canGoBack = view.canGoBack()
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String?, isReload: Boolean) {
            canGoBack = view.canGoBack() && !clearHistoryAfterLogin
            if (url != null) onPlace(DashboardLinks.nextPath(base, url))
        }
    }
}

/** One [DashboardHost] per server URL, alive across tab switches; destroyed on unpair / activity end. */
@Composable
fun rememberDashboardHost(vm: AppViewModel, base: String): DashboardHost {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var place by rememberSaveable(base) { mutableStateOf<String?>(null) }
    val host = remember(base) { DashboardHost(context, base).also { it.resumeAt = place } }
    host.onPlace = { place = it }
    host.login = { next ->
        scope.launch {
            try {
                host.loadLogin(vm.dashboardLoginUrl(next))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                host.failed(
                    when {
                        e is ApiException && e.code == 404 -> "This server has no dashboard login for the app (update the server)."
                        e is ApiException && e.code == 401 -> "Device not authorized; pair again."
                        e is ApiException && e.code == 429 -> "Too many sign-ins, try again in a minute."
                        else -> "Can't reach the server: ${e.message}"
                    },
                )
            }
        }
    }
    host.onFile = { url, name, mime, cookie -> vm.openFile(url, name, mime, cookie) }
    DisposableEffect(host) { onDispose { host.destroy() } }
    return host
}

@Composable
fun DashboardScreen(host: DashboardHost, modifier: Modifier = Modifier) {
    LaunchedEffect(host) { host.start() }
    DisposableEffect(host) {
        host.web.onResume()
        onDispose {
            host.web.onPause()
            CookieManager.getInstance().flush()
        }
    }
    Column(modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            DashboardLinks.QUICK.forEach { (label, path) ->
                AssistChip(
                    onClick = { host.open(path, inside = true) },
                    label = {
                        Text(
                            stringResource(
                                when (label) {
                                    "Files" -> R.string.dash_files
                                    "Jobs" -> R.string.dash_jobs
                                    "Errors" -> R.string.dash_errors
                                    else -> R.string.dash_overview
                                },
                            ),
                        )
                    },
                )
            }
        }
        DashboardBody(host, Modifier.weight(1f))
    }
}

@Composable
private fun DashboardBody(host: DashboardHost, modifier: Modifier) {
    Box(modifier.fillMaxSize()) {
        AndroidView(
            factory = {
                (host.refresh.parent as? ViewGroup)?.removeView(host.refresh)
                host.refresh
            },
            modifier = Modifier.fillMaxSize().blocksPagerSwipe(),
        )
        if (host.signedOut && host.error == null) {
            Card(Modifier.align(Alignment.Center).padding(24.dp).fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text(stringResource(R.string.ui_signed_out_of_the_dashboar))
                    Button(onClick = { host.retry() }) { Text(stringResource(R.string.ui_sign_in_again)) }
                }
            }
        }
        host.error?.let { msg ->
            Card(Modifier.align(Alignment.Center).padding(24.dp).fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text(msg)
                    Button(onClick = { host.retry() }) { Text(stringResource(R.string.ui_retry)) }
                }
            }
        }
    }
}

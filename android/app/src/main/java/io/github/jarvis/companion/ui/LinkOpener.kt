package io.github.jarvis.companion.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.ui.platform.UriHandler
import io.github.jarvis.companion.data.DashboardLinks

/** Where a tapped link goes. */
sealed interface LinkRoute {
    /** Same origin as the paired server: the in-app dashboard WebView, landing on [next] (path + query). */
    data class InApp(val next: String) : LinkRoute

    data object External : LinkRoute
}

/** One place that opens URLs: server links stay in the signed-in dashboard WebView, everything else goes external. */
object LinkOpener {
    /** Set by [CompanionApp] while paired: opens a dashboard path in the in-app WebView. */
    @Volatile var inApp: ((String) -> Unit)? = null

    @Volatile var base: String? = null

    /** Set by [CompanionApp]: opens a `jarvis://open/...` deep link ([EntryPoints]) inside the app. */
    @Volatile var deepLink: ((String) -> Unit)? = null

    /** Pure routing decision (unit-tested). */
    fun route(base: String?, url: String): LinkRoute {
        if (base == null || !DashboardLinks.sameOrigin(base, url)) return LinkRoute.External
        return LinkRoute.InApp(DashboardLinks.nextPath(base, url))
    }

    fun open(ctx: Context, url: String) {
        val deep = deepLink
        if (deep != null && url.startsWith(EntryPoints.SCHEME)) {
            deep(url)
            return
        }
        val route = route(base, url)
        val handler = inApp
        if (route is LinkRoute.InApp && handler != null) {
            handler(route.next)
            return
        }
        try {
            ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (_: ActivityNotFoundException) {
        }
    }

    /** For Compose `LocalUriHandler` (markdown links in chat bubbles). */
    fun uriHandler(ctx: Context): UriHandler = object : UriHandler {
        override fun openUri(uri: String) = open(ctx, uri)
    }
}

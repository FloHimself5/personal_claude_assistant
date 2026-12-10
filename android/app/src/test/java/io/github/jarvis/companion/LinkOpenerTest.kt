package io.github.jarvis.companion

import io.github.jarvis.companion.ui.LinkOpener
import io.github.jarvis.companion.ui.LinkRoute
import org.junit.Assert.assertEquals
import org.junit.Test

class LinkOpenerTest {
    private val base = "https://jarvis.example.ts.net"

    @Test fun sameOriginGoesInApp() {
        assertEquals(LinkRoute.InApp("/tasks/abc"), LinkOpener.route(base, "$base/tasks/abc"))
        assertEquals(LinkRoute.InApp("/files?x=1"), LinkOpener.route(base, "$base/files?x=1"))
    }

    @Test fun otherOriginsAndUnpairedGoExternal() {
        assertEquals(LinkRoute.External, LinkOpener.route(base, "https://example.org/tasks/abc"))
        assertEquals(LinkRoute.External, LinkOpener.route(base, "http://jarvis.example.ts.net/tasks/abc"))
        assertEquals(LinkRoute.External, LinkOpener.route(base, "geo:0,0?q=x"))
        assertEquals(LinkRoute.External, LinkOpener.route(null, "$base/tasks/abc"))
    }
}

package io.github.jarvis.companion

import java.net.InetAddress
import java.net.ServerSocket
import kotlin.concurrent.thread

/** A tiny HTTP server for controller tests: [answer] gets "METHOD /path" and returns status and JSON body.
 * [parallel]: a request that is held does not keep the others waiting. */
class TestServer(private val parallel: Boolean = false, private val answer: (String) -> Pair<Int, String>) : AutoCloseable {
    private val socket = ServerSocket(0, 20, InetAddress.getLoopbackAddress())
    val url = "http://127.0.0.1:${socket.localPort}"

    init {
        thread(isDaemon = true) {
            while (!socket.isClosed) {
                val s = runCatching { socket.accept() }.getOrNull() ?: break
                serve {
                    s.use {
                        val input = it.getInputStream().bufferedReader()
                        val request = input.readLine().split(' ')
                        var length = 0
                        while (true) {
                            val line = input.readLine()
                            if (line.isNullOrEmpty()) break
                            if (line.startsWith("content-length:", ignoreCase = true)) length = line.substringAfter(':').trim().toInt()
                        }
                        repeat(length) { input.read() }
                        val (code, body) = answer(request[0] + " " + request[1].removePrefix("/api/v1"))
                        val bytes = body.toByteArray()
                        it.getOutputStream().apply {
                            write("HTTP/1.1 $code X\r\nContent-Type: application/json\r\nContent-Length: ${bytes.size}\r\nConnection: close\r\n\r\n".toByteArray())
                            write(bytes)
                            flush()
                        }
                    }
                }
            }
        }
    }

    private fun serve(block: () -> Unit) {
        if (parallel) thread(isDaemon = true) { runCatching(block) } else runCatching(block)
    }

    override fun close() = socket.close()

    companion object {
        /** Waits until [ok] holds (controllers work on background threads). */
        fun until(ok: () -> Boolean) {
            val end = System.currentTimeMillis() + 5_000
            while (!ok()) {
                check(System.currentTimeMillis() < end) { "timed out" }
                Thread.sleep(5)
            }
        }
    }
}

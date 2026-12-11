package io.github.jarvis.companion.data

/**
 * Localised text for logic classes: they take resource ids and ask this interface, so they stay pure (the JVM tests
 * pass an English map read from `values/strings.xml`; the app passes a `Context` in the user's chosen language).
 */
fun interface Strings {
    fun get(id: Int, vararg args: Any): String
}

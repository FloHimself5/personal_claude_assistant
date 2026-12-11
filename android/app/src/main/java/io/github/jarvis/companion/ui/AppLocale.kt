package io.github.jarvis.companion.ui

import android.app.Activity
import android.app.LocaleManager
import android.content.Context
import android.content.res.Configuration
import android.os.Build
import android.os.LocaleList
import io.github.jarvis.companion.data.Strings
import java.util.Locale

/**
 * The app's language (English by default, Deutsch on request). Stored in SharedPreferences; applied by wrapping
 * the activity's context (all API levels) and, on Android 13+, also as the per-app locale so services and the
 * system's app-language screen agree.
 */
object AppLocale {
    private const val PREFS = "app_language"
    private const val KEY = "tag"
    private const val SYNCED = "synced"

    fun current(ctx: Context): String =
        AppLanguage.resolve(ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, null))

    /** [base] with the chosen language; use in `attachBaseContext`. */
    fun wrap(base: Context): Context {
        val locale = Locale.forLanguageTag(current(base))
        Locale.setDefault(locale)
        val conf = Configuration(base.resources.configuration)
        conf.setLocales(LocaleList(locale))
        return base.createConfigurationContext(conf)
    }

    /** Saves [tag] and re-applies it: the activity is recreated so every string follows. */
    fun set(activity: Activity, tag: String) {
        val t = AppLanguage.resolve(tag)
        activity.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, t).putBoolean(SYNCED, false).apply()
        if (!applySystem(activity, t)) activity.recreate() // a changed per-app locale recreates the activity itself
    }

    /** From chat (no activity): save [tag]; Android 13+ applies it at once, older versions on the next start. */
    fun setFromBackground(ctx: Context, tag: String) {
        val t = AppLanguage.resolve(tag)
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, t).putBoolean(SYNCED, false).apply()
        applySystem(ctx.applicationContext, t)
    }

    /** Android 13+: mirror the choice as the per-app locale. True when it changed (the system then recreates). */
    fun applySystem(ctx: Context, tag: String = current(ctx)): Boolean {
        if (Build.VERSION.SDK_INT < 33) return false
        return runCatching {
            val lm = ctx.getSystemService(LocaleManager::class.java) ?: return false
            if (lm.applicationLocales.toLanguageTags() == tag) return false
            lm.applicationLocales = LocaleList.forLanguageTags(tag)
            true
        }.getOrDefault(false)
    }

    /** True while the server has not been told the current choice yet. */
    fun needsSync(ctx: Context): Boolean =
        !ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(SYNCED, false)

    fun markSynced(ctx: Context) {
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(SYNCED, true).apply()
    }
}

/** [Strings] in the app's chosen language (resolved per call, so a language switch applies at once). */
fun Context.appStrings(): Strings = Strings { id, args -> AppLocale.wrap(this).getString(id, *args) }

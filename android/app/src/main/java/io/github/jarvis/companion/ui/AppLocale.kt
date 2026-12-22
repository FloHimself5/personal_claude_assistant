package io.github.jarvis.companion.ui

import android.app.Activity
import android.app.LocaleManager
import android.content.Context
import android.content.res.Configuration
import android.content.res.Resources
import android.os.Build
import android.os.LocaleList
import io.github.jarvis.companion.data.Strings
import java.util.Locale

/**
 * The app's language: the phone's until the user picks English or Deutsch. The choice is stored in SharedPreferences; applied by wrapping
 * the activity's context (all API levels) and, on Android 13+, also as the per-app locale so services and the
 * system's app-language screen agree.
 */
object AppLocale {
    private const val PREFS = "app_language"
    private const val KEY = "tag"
    /** The language the server was told last (older installs have only a flag, `synced`, and send it once more). */
    private const val SENT = "sent_tag"

    private fun prefs(ctx: Context) = (ctx.applicationContext ?: ctx).getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun current(ctx: Context): String = AppLanguage.resolve(prefs(ctx).getString(KEY, null), phoneLanguage(ctx))

    /** The phone's own first language, not the per-app one this app may have set (Android 13+). */
    private fun phoneLanguage(ctx: Context): String? = runCatching {
        val system = if (Build.VERSION.SDK_INT >= 33) ctx.getSystemService(LocaleManager::class.java)?.systemLocales else null
        (system ?: Resources.getSystem().configuration.locales).get(0)?.toLanguageTag()
    }.getOrNull()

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
        val t = AppLanguage.resolve(tag, null)
        prefs(activity).edit().putString(KEY, t).apply()
        if (!applySystem(activity, t)) activity.recreate() // a changed per-app locale recreates the activity itself
    }

    /** From chat (no activity): save [tag]; Android 13+ applies it at once, older versions on the next start. */
    fun setFromBackground(ctx: Context, tag: String) {
        val t = AppLanguage.resolve(tag, null)
        prefs(ctx).edit().putString(KEY, t).apply()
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

    /** True while the server does not know the current language: picked, or the phone's language changed. */
    fun needsSync(ctx: Context): Boolean = AppLanguage.needsSync(prefs(ctx).getString(SENT, null), current(ctx))

    /** The server has stored [tag]. */
    fun markSynced(ctx: Context, tag: String) = prefs(ctx).edit().putString(SENT, tag).apply()
}

/** [Strings] in the app's chosen language (resolved per call, so a language switch applies at once). */
fun Context.appStrings(): Strings = Strings { id, args -> AppLocale.wrap(this).getString(id, *args) }

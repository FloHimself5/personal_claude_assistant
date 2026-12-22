package io.github.jarvis.companion

import android.app.Application
import android.content.res.Configuration
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.ui.Appearance
import io.github.jarvis.companion.widget.WidgetRefresh

/** Sets the app version that every API call sends as `X-App-Version`, and the theme (widgets draw without any activity). */
class JarvisApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        Api.appVersion = runCatching { packageManager.getPackageInfo(packageName, 0).versionName }.getOrNull().orEmpty()
        Appearance.init(this)
        Appearance.onChange = { WidgetRefresh.all(this) }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        val was = Appearance.dark
        Appearance.init(this) // day/night
        if (Appearance.dark != was) WidgetRefresh.all(this)
    }
}

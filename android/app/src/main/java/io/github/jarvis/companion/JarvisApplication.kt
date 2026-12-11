package io.github.jarvis.companion

import android.app.Application
import io.github.jarvis.companion.data.Api

/** Sets the app version that every API call sends as `X-App-Version`. */
class JarvisApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        Api.appVersion = runCatching { packageManager.getPackageInfo(packageName, 0).versionName }.getOrNull().orEmpty()
    }
}

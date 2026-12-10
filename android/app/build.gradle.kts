plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "io.github.jarvis.companion"
    compileSdk = 37

    defaultConfig {
        applicationId = "io.github.jarvis.companion"
        minSdk = 29
        targetSdk = 37
        versionCode = 6
        versionName = "0.3.3"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
    buildFeatures {
        compose = true
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    implementation(libs.compose.ui.tooling.preview)
    implementation(libs.okhttp)
    implementation(libs.okhttp.sse)
    implementation(libs.zxing.embedded)
    // pull-to-refresh for the dashboard WebView (Compose's PullToRefreshBox gets no nested scroll from a WebView)
    implementation(libs.androidx.swiperefreshlayout)
    // Health Connect (on-device health store, no Play services) + WorkManager for the periodic sync
    implementation(libs.health.connect)
    implementation(libs.androidx.work)
    // home-screen widgets (Next up, Todos, Job hunt) written in Compose style
    implementation(libs.glance.appwidget)
    testImplementation(libs.junit)
    testImplementation(libs.org.json) // real org.json for JVM unit tests (android.jar only has stubs)
}

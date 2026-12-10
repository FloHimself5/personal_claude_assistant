package io.github.jarvis.companion.health

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.HealthConnectFeatures
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ActiveCaloriesBurnedRecord
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.records.WeightRecord

enum class HcAvailability { AVAILABLE, NEEDS_UPDATE, NOT_INSTALLED }

/** Health Connect availability, permissions and feature checks. */
object HealthAccess {
    private const val PROVIDER = "com.google.android.apps.healthdata"

    val SLEEP = HealthPermission.getReadPermission(SleepSessionRecord::class)
    val HEART_RATE = HealthPermission.getReadPermission(HeartRateRecord::class)
    val RESTING_HR = HealthPermission.getReadPermission(RestingHeartRateRecord::class)
    val STEPS = HealthPermission.getReadPermission(StepsRecord::class)
    val EXERCISE = HealthPermission.getReadPermission(ExerciseSessionRecord::class)
    val SPO2 = HealthPermission.getReadPermission(OxygenSaturationRecord::class)
    val WEIGHT = HealthPermission.getReadPermission(WeightRecord::class)
    val CALORIES = HealthPermission.getReadPermission(ActiveCaloriesBurnedRecord::class)
    const val HISTORY = HealthPermission.PERMISSION_READ_HEALTH_DATA_HISTORY
    const val BACKGROUND = HealthPermission.PERMISSION_READ_HEALTH_DATA_IN_BACKGROUND

    /** The data permissions (weight and calories are optional; everything else is the core set). */
    val DATA = setOf(SLEEP, HEART_RATE, RESTING_HR, STEPS, EXERCISE, SPO2, WEIGHT, CALORIES)

    fun availability(ctx: Context): HcAvailability = when (HealthConnectClient.getSdkStatus(ctx, PROVIDER)) {
        HealthConnectClient.SDK_AVAILABLE -> HcAvailability.AVAILABLE
        HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED -> HcAvailability.NEEDS_UPDATE
        else -> HcAvailability.NOT_INSTALLED
    }

    fun client(ctx: Context): HealthConnectClient? =
        if (availability(ctx) == HcAvailability.AVAILABLE) runCatching { HealthConnectClient.getOrCreate(ctx) }.getOrNull() else null

    private fun feature(client: HealthConnectClient, f: Int) =
        runCatching { client.features.getFeatureStatus(f) == HealthConnectFeatures.FEATURE_STATUS_AVAILABLE }.getOrDefault(false)

    /** Everything to ask for: data permissions plus history/background reads where Health Connect supports them. */
    fun requested(client: HealthConnectClient): Set<String> = buildSet {
        addAll(DATA)
        if (feature(client, HealthConnectFeatures.FEATURE_READ_HEALTH_DATA_HISTORY)) add(HISTORY)
        if (feature(client, HealthConnectFeatures.FEATURE_READ_HEALTH_DATA_IN_BACKGROUND)) add(BACKGROUND)
    }

    suspend fun granted(client: HealthConnectClient): Set<String> =
        runCatching { client.permissionController.getGrantedPermissions() }.getOrDefault(emptySet())

    /** Play Store page (Android 13 and lower) or the system Health Connect settings (Android 14+). */
    fun installOrOpenIntent(ctx: Context, availability: HcAvailability): Intent =
        if (availability == HcAvailability.AVAILABLE || Build.VERSION.SDK_INT >= 34) {
            Intent(HealthConnectClient.ACTION_HEALTH_CONNECT_SETTINGS)
        } else {
            Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$PROVIDER&url=healthconnect%3A%2F%2Fonboarding"))
                .setPackage("com.android.vending")
        }
}

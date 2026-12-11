package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.car.CarFilter
import io.github.jarvis.companion.car.CarSettings

private fun hasBtPermission(ctx: Context) =
    Build.VERSION.SDK_INT < 31 ||
        ContextCompat.checkSelfPermission(ctx, Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED

@SuppressLint("MissingPermission")
private fun bonded(ctx: Context): List<Pair<String, String>> =
    runCatching {
        (ctx.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager).adapter?.bondedDevices.orEmpty()
            .map { (it.name ?: it.address) to it.address }.sortedBy { it.first.lowercase() }
    }.getOrDefault(emptyList())

/** More -> Car: pick the car's Bluetooth device; Jarvis remembers where you parked when it disconnects. */
@Composable
fun CarSection() {
    val ctx = LocalContext.current
    val settings = remember { CarSettings(ctx) }
    var tick by remember { mutableIntStateOf(0) }
    var granted by remember { mutableStateOf(hasBtPermission(ctx)) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted = it; tick++ }
    val chosen = remember(tick) { settings.name }

    Text(stringResource(R.string.sec_car_title), style = androidx.compose.material3.MaterialTheme.typography.titleMedium)
    Text(
        stringResource(R.string.ui_car_explain),
        style = androidx.compose.material3.MaterialTheme.typography.bodySmall,
    )
    if (!granted) {
        Text(stringResource(R.string.ui_android_needs_the_nearby_d))
        OutlinedButton(onClick = { launcher.launch(Manifest.permission.BLUETOOTH_CONNECT) }) { Text(stringResource(R.string.loc_allow)) }
        return
    }
    Text(if (chosen != null) "Car: $chosen" else "No car selected")
    if (chosen != null) OutlinedButton(onClick = { settings.clear(); tick++ }) { Text(stringResource(R.string.ui_forget_car)) }
    val devices = remember(tick, granted) { bonded(ctx) }
    if (devices.isEmpty()) Text(stringResource(R.string.ui_no_paired_bluetooth_device))
    val suggested = CarFilter.suggested(devices)
    val single = suggested.singleOrNull()
    if (single != null && settings.address == null) {
        Text(stringResource(R.string.ui_car_found, single.first))
        OutlinedButton(onClick = { settings.choose(single.second, single.first); tick++ }) { Text(stringResource(R.string.ui_use_this_car)) }
    }
    CarFilter.ordered(devices).forEach { (name, addr) ->
        OutlinedButton(onClick = { settings.choose(addr, name); tick++ }) {
            Text(if (addr == settings.address) "$name (selected)" else if (name in suggested.map { it.first }) "$name (suggested)" else name)
        }
    }
}

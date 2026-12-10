package io.github.jarvis.companion.car

import android.bluetooth.BluetoothDevice

/** What the car receiver does with a Bluetooth broadcast. */
enum class CarEventKind(val wire: String) { CONNECTED("connected"), DISCONNECTED("disconnected") }

/** Pure filter logic (unit-tested): only the chosen car's ACL connect/disconnect events count. */
object CarFilter {
    fun kind(action: String?, deviceAddress: String?, carAddress: String?): CarEventKind? {
        if (carAddress.isNullOrBlank() || deviceAddress.isNullOrBlank()) return null
        if (!deviceAddress.equals(carAddress, ignoreCase = true)) return null
        return when (action) {
            BluetoothDevice.ACTION_ACL_CONNECTED -> CarEventKind.CONNECTED
            BluetoothDevice.ACTION_ACL_DISCONNECTED -> CarEventKind.DISCONNECTED
            else -> null
        }
    }
}

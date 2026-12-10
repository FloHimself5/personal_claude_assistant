package io.github.jarvis.companion.car

import android.bluetooth.BluetoothDevice

/** What the car receiver does with a Bluetooth broadcast. */
enum class CarEventKind(val wire: String) { CONNECTED("connected"), DISCONNECTED("disconnected") }

/** Pure filter logic (unit-tested): only the chosen car's ACL connect/disconnect events count. */
object CarFilter {
    /** Bonded devices whose name starts with this are suggested as the car (the shared car's head unit). */
    const val SUGGEST_PREFIX = "KDC"

    /** Devices (name to address) whose name starts with [prefix], ignoring case. */
    fun suggested(devices: List<Pair<String, String>>, prefix: String = SUGGEST_PREFIX): List<Pair<String, String>> =
        if (prefix.isBlank()) emptyList() else devices.filter { it.first.startsWith(prefix, ignoreCase = true) }

    /** Suggested devices first, then the rest (each group keeps its order). */
    fun ordered(devices: List<Pair<String, String>>, prefix: String = SUGGEST_PREFIX): List<Pair<String, String>> {
        val s = suggested(devices, prefix)
        return s + devices.filterNot { it in s }
    }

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

package io.github.jarvis.companion.car

import android.content.Context

/** The chosen car (Bluetooth address + name), kept in SharedPreferences. */
class CarSettings(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("car", Context.MODE_PRIVATE)

    var address: String?
        get() = prefs.getString("address", null)
        private set(v) = prefs.edit().putString("address", v).apply()
    var name: String?
        get() = prefs.getString("name", null)
        private set(v) = prefs.edit().putString("name", v).apply()

    fun choose(address: String, name: String) {
        this.address = address
        this.name = name
    }

    fun clear() = prefs.edit().remove("address").remove("name").apply()
}

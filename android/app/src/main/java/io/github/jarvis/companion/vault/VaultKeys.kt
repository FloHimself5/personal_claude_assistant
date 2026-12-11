package io.github.jarvis.companion.vault

import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * "Unlock with fingerprint / screen lock": the derived vault key, wrapped by an Android Keystore key that only works
 * for 30 s after a biometric or device-credential check (setUserAuthenticationRequired). The wrapped copy and the
 * optional passphrase hint stay on this phone (app backup is off). A new fingerprint invalidates the Keystore key;
 * then the passphrase is needed once more.
 */
class VaultKeys(private val ctx: Context) {
    private val prefs = ctx.getSharedPreferences("vault", Context.MODE_PRIVATE)

    var hint: String
        get() = prefs.getString("hint", "").orEmpty()
        set(v) = prefs.edit().putString("hint", v.trim().take(120)).apply()

    /** A wrapped key for the vault config with this [salt] exists (stale after a passphrase change). */
    fun hasQuickUnlock(salt: String): Boolean =
        prefs.getString("wrap_salt", null) == salt && prefs.getString("wrapped", null) != null

    fun forgetQuickUnlock() {
        prefs.edit().remove("wrapped").remove("wrap_iv").remove("wrap_salt").apply()
        runCatching { keystore().deleteEntry(ALIAS) }
    }

    /** Device has a screen lock (needed for an auth-bound Keystore key). */
    fun canQuickUnlock(): Boolean {
        val bm = ctx.getSystemService(BiometricManager::class.java) ?: return false
        return if (Build.VERSION.SDK_INT >= 30) {
            bm.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL) == BiometricManager.BIOMETRIC_SUCCESS
        } else {
            ctx.getSystemService(android.app.KeyguardManager::class.java)?.isDeviceSecure == true
        }
    }

    /** Call right after a successful [authenticate]. */
    fun wrap(key: ByteArray, salt: String) {
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, wrapKey(create = true)) }
        val wrapped = c.doFinal(key)
        prefs.edit()
            .putString("wrapped", VaultCrypto.b64(wrapped))
            .putString("wrap_iv", VaultCrypto.b64(c.iv))
            .putString("wrap_salt", salt)
            .apply()
    }

    /** Call right after a successful [authenticate]; null when the wrapped key is gone or invalidated. */
    fun unwrap(salt: String): ByteArray? {
        if (!hasQuickUnlock(salt)) return null
        return try {
            val iv = VaultCrypto.unb64(prefs.getString("wrap_iv", null) ?: return null)
            val c = Cipher.getInstance("AES/GCM/NoPadding").apply {
                init(Cipher.DECRYPT_MODE, wrapKey(create = false) ?: return null, GCMParameterSpec(128, iv))
            }
            c.doFinal(VaultCrypto.unb64(prefs.getString("wrapped", null) ?: return null))
        } catch (e: android.security.keystore.KeyPermanentlyInvalidatedException) {
            forgetQuickUnlock()
            null
        }
    }

    /** System biometric / screen-lock prompt (framework API: no extra library). */
    fun authenticate(activity: android.app.Activity, title: String, subtitle: String, onResult: (ok: Boolean, error: String?) -> Unit) {
        val b = BiometricPrompt.Builder(activity).setTitle(title).setSubtitle(subtitle)
        if (Build.VERSION.SDK_INT >= 30) {
            b.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
        } else {
            @Suppress("DEPRECATION")
            b.setDeviceCredentialAllowed(true)
        }
        val main = Handler(Looper.getMainLooper())
        b.build().authenticate(CancellationSignal(), { main.post(it) }, object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = onResult(true, null)
            override fun onAuthenticationError(errorCode: Int, errString: CharSequence) = onResult(false, errString.toString())
        })
    }

    private fun keystore(): KeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun wrapKey(create: Boolean): SecretKey? {
        (keystore().getKey(ALIAS, null) as? SecretKey)?.let { return it }
        if (!create) return null
        val spec = KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true)
            .apply {
                if (Build.VERSION.SDK_INT >= 30) {
                    setUserAuthenticationParameters(AUTH_SECONDS, KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
                } else {
                    @Suppress("DEPRECATION")
                    setUserAuthenticationValidityDurationSeconds(AUTH_SECONDS)
                }
            }
            .build()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply { init(spec) }.generateKey()
    }

    companion object {
        private const val ALIAS = "jarvis_vault_wrap"
        private const val AUTH_SECONDS = 30
    }
}

/** The unlocked key lives only in memory; it is wiped on lock and 2 minutes after the vault left the screen. */
object VaultSession {
    const val AUTO_LOCK_MS = 2 * 60 * 1000L
    private val main = Handler(Looper.getMainLooper())
    private val lockTask = Runnable { lock() }

    @Volatile private var key: ByteArray? = null
    @Volatile var salt: String? = null
        private set
    private val listeners = mutableSetOf<() -> Unit>()

    fun unlock(k: ByteArray, forSalt: String) {
        lock()
        key = k
        salt = forSalt
    }

    /** The key for the vault config with [forSalt], or null when locked / out of date. */
    fun key(forSalt: String?): ByteArray? = key?.takeIf { forSalt == null || forSalt == salt }

    val unlocked get() = key != null

    fun lock() {
        key?.fill(0)
        key = null
        salt = null
        listeners.toList().forEach { it() }
    }

    fun onLock(l: () -> Unit) { listeners += l }
    fun offLock(l: () -> Unit) { listeners -= l }

    fun leftScreen() { main.removeCallbacks(lockTask); main.postDelayed(lockTask, AUTO_LOCK_MS) }
    fun backOnScreen() = main.removeCallbacks(lockTask)
}

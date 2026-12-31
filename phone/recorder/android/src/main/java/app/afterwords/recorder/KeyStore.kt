package app.afterwords.recorder

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.GeneralSecurityException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Locks a short text with a key that the phone makes and keeps. The app never sees that key. */
internal object KeyStore {
    private const val STORE = "AndroidKeyStore"
    private const val NAME = "afterwords"
    private const val WAY = "AES/GCM/NoPadding"
    private const val START_BYTES = 12
    private const val CHECK_BITS = 128

    fun seal(text: ByteArray): ByteArray? = attempt("lock") {
        val cipher = Cipher.getInstance(WAY).apply { init(Cipher.ENCRYPT_MODE, key()) }
        cipher.iv + cipher.doFinal(text)
    }

    fun unseal(sealed: ByteArray): ByteArray? = attempt("open") {
        val start = GCMParameterSpec(CHECK_BITS, sealed, 0, START_BYTES)
        val cipher = Cipher.getInstance(WAY).apply { init(Cipher.DECRYPT_MODE, key(), start) }
        cipher.doFinal(sealed, START_BYTES, sealed.size - START_BYTES)
    }

    @Synchronized
    private fun key(): SecretKey {
        val store = java.security.KeyStore.getInstance(STORE).apply { load(null) }
        (store.getKey(NAME, null) as? SecretKey)?.let { return it }
        val both = KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        val wishes = KeyGenParameterSpec.Builder(NAME, both)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, STORE).apply { init(wishes) }.generateKey()
    }

    private fun attempt(what: String, run: () -> ByteArray): ByteArray? = try {
        run()
    } catch (error: GeneralSecurityException) {
        refused(what, error)
    } catch (error: RuntimeException) {
        // Some phones' key stores throw their own.
        refused(what, error)
    }

    private fun refused(what: String, error: Exception): ByteArray? {
        Core.log("the key store could not $what: ${error.javaClass.simpleName}")
        return null
    }
}

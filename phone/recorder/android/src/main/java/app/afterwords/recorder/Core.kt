package app.afterwords.recorder

import android.content.Context

/** The shared Rust code in `recorder/src/android.rs`, which writes the file. The app has loaded it already. */
internal object Core {
    /** The same numbers as `code` in `recorder/src/lib.rs`. */
    enum class Notice {
        TAKEN, MIC_SILENT, LOW_DISK, DISK_FULL, TIME_LIMIT, FILE_ERROR, NOT_RECORDING;

        val ended get() = this >= DISK_FULL
    }

    fun sound(samples: ShortArray, count: Int) = notice(push(samples, count))

    /** Whether the recording still runs. During a pause no sound tells that. */
    fun ask() = notice(check())

    private fun notice(code: Int) = Notice.entries.getOrElse(code) { Notice.NOT_RECORDING }

    /** The microphone was opened, so the next sound is its first. */
    @JvmStatic external fun opened()
    @JvmStatic private external fun push(samples: ShortArray, count: Int): Int
    @JvmStatic private external fun check(): Int
    /** Passes over sound that is not the microphone's. */
    @JvmStatic external fun skip(count: Int)
    /** The phone took the microphone away. The next sound ends the pause. */
    @JvmStatic external fun pause()
    /** Ends the recording and waits until it is saved. */
    @JvmStatic external fun finish()
    /** Rust can call `startWork` from now on. */
    @JvmStatic external fun ready()
    /** 1000 and the percentage while a transcript is written, 2000 while the speech model is fetched, else 0. */
    @JvmStatic external fun work(): Int

    @Volatile private var context: Context? = null

    fun open(context: Context) {
        this.context = context
        ready()
    }

    /** `recorder/src/android.rs` calls this from a thread of its own when there is work. */
    @JvmStatic fun startWork() {
        WorkService.start(context ?: return)
    }

    /** `recorder/src/android.rs` calls these two for the keys that the person typed. */
    @JvmStatic fun seal(text: ByteArray): ByteArray? = KeyStore.seal(text)
    @JvmStatic fun unseal(sealed: ByteArray): ByteArray? = KeyStore.unseal(sealed)

    /** Never pass sound, names or the name of a recording. */
    @JvmStatic external fun log(text: String)
}

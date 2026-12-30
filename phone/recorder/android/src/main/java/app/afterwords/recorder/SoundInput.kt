package app.afterwords.recorder

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.SystemClock
import kotlin.math.PI
import kotlin.math.sin

internal const val RATE = 16_000

/** Where the sound comes from: the microphone, or a beep in the test. */
internal interface SoundInput {
    /** Gives what has come in since the last time, without waiting. Less than 0 is an error. */
    fun read(into: ShortArray): Int
    /** A call has the microphone, or it is switched off for all apps. What comes in then is only zeros. */
    val taken: Boolean
    fun close()
}

internal class Microphone(context: Context) : SoundInput {
    private val record = open(context)

    override fun read(into: ShortArray) = record.read(into, 0, into.size, AudioRecord.READ_NON_BLOCKING)

    override val taken get() = record.activeRecordingConfiguration?.isClientSilenced == true

    override fun close() = record.release()

    private companion object {
        // The app asks for the permission before it gets here.
        @SuppressLint("MissingPermission")
        fun open(context: Context): AudioRecord {
            val format = AudioFormat.Builder()
                .setSampleRate(RATE)
                .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .build()
            val record = AudioRecord.Builder()
                .setAudioSource(MediaRecorder.AudioSource.MIC)
                .setAudioFormat(format)
                // Four seconds, so that a busy phone loses nothing.
                .setBufferSizeInBytes(4 * RATE * 2)
                .build()
            try {
                // A headset would replace the phone's own microphone, which hears the whole room.
                val audio = context.getSystemService(AudioManager::class.java)
                audio.getDevices(AudioManager.GET_DEVICES_INPUTS)
                    .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_MIC }
                    ?.let { record.preferredDevice = it }
                record.startRecording()
                check(record.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "the microphone did not start" }
            } catch (error: Exception) {
                record.release()
                throw error
            }
            return record
        }
    }
}

/** A beep every second in place of the microphone, for the test in the emulator. It takes the same way as real sound. */
internal class Beep : SoundInput {
    private val started = SystemClock.elapsedRealtimeNanos()
    private var sent = 0L

    /** As in a call: the phone gives zeros for a while. */
    override val taken get() = sent in 26 * RATE / 5..42 * RATE / 5

    override fun read(into: ShortArray): Int {
        val passed = (SystemClock.elapsedRealtimeNanos() - started) / (1_000_000_000 / RATE)
        val count = (passed - sent).coerceAtMost(into.size.toLong()).toInt()
        for (i in 0 until count) {
            // A tenth of a second of 1 kHz at each whole second, three tenths at every tenth, as
            // `scripts/check_beeps.py` expects. Otherwise a very soft hum: a real room is never silent.
            val at = sent + i
            val beeps = at % RATE < RATE / 10 * (if (at / RATE % 10 == 0L) 3 else 1)
            into[i] = if (at in 26 * RATE / 5..42 * RATE / 5) 0 else ((if (beeps) 16_000 else 30) * sin(2 * PI * 1_000 * at / RATE)).toInt().toShort()
        }
        sent += count
        return count
    }

    override fun close() = Unit
}

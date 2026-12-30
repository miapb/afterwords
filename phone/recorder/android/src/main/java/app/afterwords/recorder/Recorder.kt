package app.afterwords.recorder

import android.content.Context
import android.os.Process
import android.os.SystemClock

/**
 * Keeps the microphone running through calls, alarms and headphones. One thread reads the sound and does everything
 * else too, so nothing here can get in its own way. `RecordService` keeps the app alive meanwhile.
 */
internal class Recorder(private val context: Context, private val useBeep: Boolean) {
    private var input: SoundInput? = null
    private var told = false
    private var pausedAt = 0L
    private var lastSound = 0L
    private var nextTry = 0L
    private var nextLook = 0L

    @Volatile var paused = false
        private set
    /** Something else has the microphone, so the phone gives zeros. */
    @Volatile private var taken = false
    @Volatile private var running = true
    @Volatile private var tryNow = false
    private val thread = Thread({ run() }, "AfterWords microphone")

    /** Fails when the phone doesn't give the microphone. */
    fun start() {
        open()
        thread.start()
    }

    /** Waits until the last sound is handed over. */
    fun stop() {
        running = false
        if (Thread.currentThread() != thread) thread.join(2_000)
    }

    /** The person asks to go on after a pause. False when something else still has the microphone. */
    fun resume(): Boolean {
        tryNow = !taken
        return tryNow
    }

    private fun open() {
        close()
        lastSound = SystemClock.elapsedRealtime()
        taken = false
        nextLook = lastSound
        input = if (useBeep) Beep() else Microphone(context)
        Core.opened()
    }

    private fun close() {
        input?.close()
        input = null
    }

    private fun run() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
        val samples = ShortArray(4 * RATE)
        try {
            while (running) {
                Thread.sleep(100)
                try {
                    step(samples)
                } catch (error: Exception) {
                    // The next step opens the microphone again.
                    Core.log("unexpected: ${error.javaClass.simpleName}")
                    close()
                }
            }
            val last = input?.takeUnless { paused }?.read(samples) ?: 0
            if (last > 0) Core.sound(samples, last)
        } finally {
            close()
            Notify.clearPaused(context)
        }
    }

    private fun step(samples: ShortArray) {
        val now = SystemClock.elapsedRealtime()
        // Waits a few seconds, so that a short sound from the phone doesn't show it.
        if (paused && !told && now - pausedAt > 3_000) {
            told = true
            Notify.paused(context)
        }
        if (paused) {
            tell(Core.ask())
            if (!running) return
        }
        if (tryNow) {
            tryNow = false
            if (paused) return reopen(now)
        }
        val input = input ?: return if (now >= nextTry) reopen(now) else Unit

        val count = input.read(samples)
        if (count < 0) {
            Core.log("the microphone stopped: $count")
            return if (now >= nextTry) reopen(now) else close()
        }
        if (count == 0) {
            // The phone doesn't always say when the sound stops.
            if (now - lastSound > 2_000 && now >= nextTry) reopen(now)
            return
        }
        lastSound = now
        if (now >= nextLook) {
            // Asks the phone's sound system, so not at every read.
            nextLook = now + 500
            taken = input.taken
        }
        if (taken) {
            if (!paused) pause("a call, another app or a switched-off microphone", now)
            return Core.skip(count)
        }
        if (paused) goOn()
        tell(Core.sound(samples, count))
    }

    private fun tell(notice: Core.Notice) {
        if (notice == Core.Notice.TAKEN) return
        Notify.about(context, notice)
        if (notice.ended) {
            running = false
            RecordService.stop(context, this)
        }
    }

    /** The microphone stopped by itself. What is missed is counted as lost, or as a pause when it takes long. */
    private fun reopen(now: Long) {
        // Before the microphone is opened, so that its first sound comes after the pause.
        if (!paused && now - lastSound > 10_000) pause("no sound arrives", now)
        val heard = lastSound
        try {
            open()
            Core.log("microphone on again")
        } catch (error: Exception) {
            Core.log("could not start the microphone: ${error.javaClass.simpleName}")
            close()
        }
        // Kept, so that a microphone that starts without giving sound is not tried for ever without a word.
        if (!paused) lastSound = heard
        nextTry = now + if (paused) 5_000 else 2_000
    }

    private fun pause(reason: String, now: Long) {
        Core.log("paused: $reason")
        Core.pause()
        paused = true
        told = false
        pausedAt = now
        RecordService.show(context)
    }

    private fun goOn() {
        Core.log("the microphone is free again")
        paused = false
        Notify.clearPaused(context)
        RecordService.show(context)
    }
}

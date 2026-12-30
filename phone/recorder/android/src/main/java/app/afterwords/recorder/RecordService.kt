package app.afterwords.recorder

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat

/**
 * Tells the phone that a recording runs, so that it goes on with the screen locked and after AfterWords is swiped away.
 * Everything here happens on the main thread, except `show`.
 */
internal class RecordService : Service() {
    private var awake: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) {
            stopByPerson()
            return START_NOT_STICKY
        }
        try {
            // Also when the recording ended already: the phone ends an app that asks for this and then doesn't do it.
            ServiceCompat.startForeground(
                this, Notify.RECORDING, Notify.recording(this, startedAt, recorder?.paused == true),
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE,
            )
            inForeground = true
        } catch (error: Exception) {
            Core.log("the phone refused to record in the background: ${error.javaClass.simpleName}")
            Notify.refused(this)
            stopByPerson()
            return START_NOT_STICKY
        }
        if (recorder == null) stopSelf(startId) else stayAwake()
        // After a crash there is no microphone to go on with; the next start repairs the file.
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        inForeground = false
        awake?.takeIf { it.isHeld }?.release()
        awake = null
    }

    private fun stayAwake() {
        if (awake != null) return
        awake = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "AfterWords:recording")
            // Longer than the longest recording.
            .apply { acquire(9 * 60 * 60 * 1000L) }
    }

    /** Stop in the notification. The interface may not even be there. */
    private fun stopByPerson() {
        val context = applicationContext
        val ending = recorder
        // Also when there is nothing to stop, or when the phone refused.
        if (ending == null || !inForeground) stopSelf()
        if (ending == null) return
        Thread {
            ending.stop()
            Core.finish()
            stop(context, ending)
        }.start()
    }

    companion object {
        const val STOP = "app.afterwords.recorder.STOP"

        private val main = Handler(Looper.getMainLooper())
        @Volatile private var recorder: Recorder? = null
        @Volatile private var inForeground = false
        private var startedAt = 0L

        /** Fails when the phone doesn't give the microphone. */
        fun start(context: Context, useBeep: Boolean) {
            // Two would write into the same recording.
            recorder?.stop()
            val started = Recorder(context, useBeep)
            started.start()
            recorder = started
            startedAt = System.currentTimeMillis()
            try {
                ContextCompat.startForegroundService(context, Intent(context, RecordService::class.java))
            } catch (error: Exception) {
                Core.log("the phone refused to record: ${error.javaClass.simpleName}")
                recorder = null
                started.stop()
                throw error
            }
        }

        /** Lets the microphone and the phone go. The file is finished elsewhere. */
        fun stop(context: Context, which: Recorder? = recorder) {
            val ended = which ?: return
            ended.stop()
            main.post {
                if (recorder !== ended) return@post
                recorder = null
                // One that is only starting ends itself.
                if (inForeground) context.stopService(Intent(context, RecordService::class.java))
            }
        }

        /** False when something else still has the microphone. */
        fun resume() = recorder?.resume() ?: true

        fun show(context: Context) {
            main.post {
                val paused = recorder?.paused
                if (paused != null && inForeground) {
                    Notify.show(context, Notify.RECORDING, Notify.recording(context, startedAt, paused))
                }
            }
        }
    }
}

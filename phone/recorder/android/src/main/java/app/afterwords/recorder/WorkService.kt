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
 * Tells the phone that a transcript is written or the speech model is fetched, so that it goes on with the screen locked
 * and in another app. The work itself is in `speech/`: this only looks whether it goes on, and ends when it doesn't.
 */
internal class WorkService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private var awake: PowerManager.WakeLock? = null
    private var idleLooks = 0
    private var lastStart = 0

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStart = startId
        try {
            ServiceCompat.startForeground(
                this, Notify.WORK, Notify.work(this, Core.work()), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC,
            )
        } catch (error: Exception) {
            Core.log("the phone refused to work in the background: ${error.javaClass.simpleName}")
            end()
            return START_NOT_STICKY
        }
        if (awake == null) {
            awake = getSystemService(PowerManager::class.java)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "AfterWords:work")
                // As long as Android lets it work.
                .apply { acquire(6 * 60 * 60 * 1000L) }
        }
        idleLooks = 0
        main.removeCallbacksAndMessages(null)
        main.postDelayed(::look, 1_000)
        return START_NOT_STICKY
    }

    private fun look() {
        val work = Core.work()
        // Waits a moment, because the next recording may follow at once.
        idleLooks = if (work > 0) 0 else idleLooks + 1
        if (idleLooks > 2) return end()
        if (work > 0) Notify.show(this, Notify.WORK, Notify.work(this, work))
        main.postDelayed(::look, 1_000)
    }

    /** After six hours in a day. The work goes on when the app is opened. */
    override fun onTimeout(startId: Int, fgsType: Int) = end()

    /** Not when it was just asked for again: the phone ends an app whose service doesn't come. */
    private fun end() {
        stopSelf(lastStart)
    }

    override fun onDestroy() {
        main.removeCallbacksAndMessages(null)
        awake?.takeIf { it.isHeld }?.release()
        awake = null
    }

    companion object {
        /** The phone refuses this when the app is not open, except just after Stop in the notification. */
        fun start(context: Context) {
            try {
                ContextCompat.startForegroundService(context, Intent(context, WorkService::class.java))
            } catch (error: Exception) {
                Core.log("the phone refused to work in the background: ${error.javaClass.simpleName}")
            }
        }
    }
}

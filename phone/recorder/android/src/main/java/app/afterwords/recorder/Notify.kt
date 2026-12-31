package app.afterwords.recorder

import android.annotation.SuppressLint
import android.app.Notification
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationChannelCompat
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat

/** Tells about the recording while the phone is locked or another app is open. */
internal object Notify {
    const val RECORDING = 1
    private const val PAUSED = 2
    private const val MICROPHONE = 3
    private const val DISK = 4
    private const val ENDED = 5
    const val WORK = 6

    private const val QUIET = "recording"
    private const val ALERT = "alerts"
    private const val TEXT = "transcripts"

    /** Stands there as long as the recording runs. */
    fun recording(context: Context, startedAt: Long, paused: Boolean): Notification {
        val stop = PendingIntent.getService(
            context, 0, Intent(context, RecordService::class.java).setAction(RecordService.STOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return builder(context, QUIET)
            .setContentTitle(if (paused) "Recording paused" else "Recording")
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setWhen(startedAt)
            .setUsesChronometer(!paused)
            .setShowWhen(!paused)
            // At once, and not only after ten seconds.
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .addAction(0, "Stop", stop)
            .build()
    }

    /** Stands there as long as `work` (see `Core.work`) goes on. */
    fun work(context: Context, work: Int): Notification =
        builder(context, TEXT)
            .setContentTitle(if (work >= 2000) "Getting the speech model" else "Writing the transcript")
            .setProgress(100, work % 1000, false)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .build()

    fun paused(context: Context) = tell(
        context, PAUSED, "Recording paused",
        "Something else needs the microphone, or it is switched off. The recording goes on by itself after that.",
    )

    fun clearPaused(context: Context) = NotificationManagerCompat.from(context).cancel(PAUSED)

    fun refused(context: Context) = tell(
        context, ENDED, "Recording stopped", "The phone did not let it go on. What was recorded is saved.",
    )

    fun about(context: Context, notice: Core.Notice) = when (notice) {
        Core.Notice.TAKEN, Core.Notice.NOT_RECORDING -> Unit
        Core.Notice.MIC_SILENT ->
            tell(context, MICROPHONE, "No sound", "The microphone may be switched off. Open AfterWords to check.")
        Core.Notice.LOW_DISK ->
            tell(context, DISK, "Little space left", "The recording stops and is saved when the phone is full.")
        Core.Notice.DISK_FULL ->
            tell(context, ENDED, "Recording stopped", "The phone is full. What was recorded is saved.")
        Core.Notice.TIME_LIMIT -> tell(
            context, ENDED, "Recording stopped", "It reached 8 hours, the longest AfterWords can use. It is saved.",
        )
        Core.Notice.FILE_ERROR -> tell(
            context, ENDED, "Recording stopped",
            "The phone could not save more. What was saved until then is kept.",
        )
    }

    // Without the permission the phone shows nothing, which the app tells before it records.
    @SuppressLint("MissingPermission")
    fun show(context: Context, id: Int, notification: Notification) =
        NotificationManagerCompat.from(context).notify(id, notification)

    private fun tell(context: Context, id: Int, title: String, text: String) {
        val notification = builder(context, ALERT)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .build()
        show(context, id, notification)
    }

    private fun builder(context: Context, channel: String): NotificationCompat.Builder {
        NotificationManagerCompat.from(context).createNotificationChannelsCompat(
            listOf(
                NotificationChannelCompat.Builder(QUIET, NotificationManagerCompat.IMPORTANCE_LOW)
                    .setName("Recording now").build(),
                NotificationChannelCompat.Builder(ALERT, NotificationManagerCompat.IMPORTANCE_HIGH)
                    .setName("Problems with a recording").build(),
                NotificationChannelCompat.Builder(TEXT, NotificationManagerCompat.IMPORTANCE_LOW)
                    .setName("Writing a transcript").build(),
            ),
        )
        val open = context.packageManager.getLaunchIntentForPackage(context.packageName)
            ?.let { PendingIntent.getActivity(context, 0, it, PendingIntent.FLAG_IMMUTABLE) }
        return NotificationCompat.Builder(context, channel)
            .setSmallIcon(R.drawable.recorder_microphone)
            .setContentIntent(open)
    }
}

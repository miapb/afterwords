package app.afterwords.recorder

import android.Manifest
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.Permission
import app.tauri.annotation.PermissionCallback
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import app.tauri.plugin.PluginManager
import java.io.File

@InvokeArg
internal class StartArgs {
    var beep: Boolean = false
}

@InvokeArg
internal class ShareArgs {
    lateinit var path: String
}

@InvokeArg
internal class PageArgs {
    lateinit var url: String
}

@InvokeArg
internal class PlayArgs {
    lateinit var path: String
    lateinit var id: String
    var fromMs: Int = 0
}

/** What `recorder/src/commands.rs` calls. Calls arrive on the main thread, so none of them may take long. */
@TauriPlugin(
    permissions = [
        Permission(strings = [Manifest.permission.RECORD_AUDIO], alias = "microphone"),
        Permission(strings = [Manifest.permission.POST_NOTIFICATIONS], alias = "notifications"),
    ],
)
class RecorderPlugin(activity: Activity) : Plugin(activity) {
    // Not the activity: the recorder lives longer, because it goes on after AfterWords is swiped away.
    private val context: Context = activity.applicationContext
    private val player = Player(context)

    init {
        Core.open(context)
    }

    private val microphoneAllowed
        get() = ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    @Command
    fun prepare(invoke: Invoke) =
        requestPermissionForAliases(arrayOf("microphone", "notifications"), invoke, "prepared")

    @PermissionCallback
    fun prepared(invoke: Invoke) = invoke.resolve(
        JSObject()
            .put("microphone", microphoneAllowed)
            .put("notifications", NotificationManagerCompat.from(context).areNotificationsEnabled()),
    )

    @Command
    fun startRecording(invoke: Invoke) {
        val args = invoke.parseArgs(StartArgs::class.java)
        if (!microphoneAllowed) return invoke.reject("the microphone is not allowed", "microphone-off")
        player.stop()
        try {
            RecordService.start(context, args.beep)
            invoke.resolve()
        } catch (error: Exception) {
            Core.log("could not start: ${error.javaClass.simpleName}")
            invoke.reject("the microphone could not start", "microphone-busy")
        }
    }

    @Command
    fun resumeRecording(invoke: Invoke) =
        if (RecordService.resume()) invoke.resolve()
        else invoke.reject("the microphone is still in use", "microphone-busy")

    @Command
    fun stopRecording(invoke: Invoke) {
        RecordService.stop(context)
        invoke.resolve()
    }

    @Command
    fun share(invoke: Invoke) {
        val file = File(invoke.parseArgs(ShareArgs::class.java).path)
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        val send = Intent(Intent.ACTION_SEND)
            .setType(if (file.extension == "wav") "audio/x-wav" else "text/plain")
            .putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        // Lets the Share screen itself read the name.
        send.clipData = ClipData.newRawUri(null, uri)
        open(Intent.createChooser(send, null))
        invoke.resolve()
    }

    @Command
    fun play(invoke: Invoke) {
        val args = invoke.parseArgs(PlayArgs::class.java)
        try {
            player.play(args.path, args.id, args.fromMs)
            invoke.resolve()
        } catch (error: Exception) {
            player.stop()
            invoke.reject("could not play: ${error.javaClass.simpleName}", "cannot-play")
        }
    }

    @Command
    fun stopPlaying(invoke: Invoke) {
        player.stop()
        invoke.resolve()
    }

    @Command
    fun player(invoke: Invoke) =
        invoke.resolve(JSObject().put("id", player.id).put("positionMs", player.positionMs))

    @Command
    fun openSettings(invoke: Invoke) {
        open(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
        invoke.resolve()
    }

    @Command
    fun roomBelow(invoke: Invoke) {
        // The window that is open now: this plugin may be older, because the recorder goes on without one.
        val window = PluginManager.activity?.window ?: return invoke.reject("no window", "no-window")
        val insets = ViewCompat.getRootWindowInsets(window.decorView)
        val below = insets?.getInsets(WindowInsetsCompat.Type.navigationBars())?.bottom ?: 0
        invoke.resolve(JSObject().put("below", below / context.resources.displayMetrics.density.toDouble()))
    }

    @Command
    fun openPage(invoke: Invoke) {
        try {
            open(Intent(Intent.ACTION_VIEW, Uri.parse(invoke.parseArgs(PageArgs::class.java).url)))
            invoke.resolve()
        } catch (_: ActivityNotFoundException) {
            invoke.reject("no browser", "no-browser")
        }
    }

    /** The phone refuses the service when the app is not open, so that is asked again here. */
    override fun onResume(activity: AppCompatActivity) {
        if (Core.work() > 0) Core.startWork()
    }

    /** Only a recording goes on without the app; one that plays would have no button to stop it. */
    override fun onDestroy(activity: AppCompatActivity) {
        if (!activity.isChangingConfigurations) player.stop()
    }

    private fun open(intent: Intent) = context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
}

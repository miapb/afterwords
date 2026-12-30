package app.afterwords.recorder

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer

/** Plays one recording. Used on the main thread only. */
internal class Player(context: Context) {
    private val audio = context.getSystemService(AudioManager::class.java)
    private val speech = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()
    // Other sound stops meanwhile, and this stops when a call comes.
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
        .setAudioAttributes(speech)
        .setOnAudioFocusChangeListener { if (it < 0) stop() }
        .build()
    private var player: MediaPlayer? = null

    var id: String? = null
        private set
    val positionMs get() = player?.currentPosition ?: 0

    fun play(path: String, id: String, fromMs: Int) {
        player?.takeIf { id == this.id }?.let { return it.seekTo(fromMs) }
        stop()
        val player = MediaPlayer()
        this.player = player
        this.id = id
        player.setAudioAttributes(speech)
        player.setOnCompletionListener { stop() }
        player.setOnErrorListener { _, _, _ -> stop(); true }
        player.setDataSource(path)
        player.prepare()
        player.seekTo(fromMs)
        audio.requestAudioFocus(focus)
        player.start()
    }

    fun stop() {
        val player = player ?: return
        this.player = null
        id = null
        player.release()
        audio.abandonAudioFocusRequest(focus)
    }
}

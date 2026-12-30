import AVFAudio

/// Plays one recording. Used on the main thread only.
final class Player: NSObject, AVAudioPlayerDelegate {
  private var player: AVAudioPlayer?
  private(set) var id: String?

  var positionMs: UInt64 { UInt64((player?.currentTime ?? 0) * 1000) }

  func play(_ path: String, id: String, fromMs: UInt64) throws {
    if id == self.id, let player {
      player.currentTime = Double(fromMs) / 1000
      return
    }
    stop()
    let session = AVAudioSession.sharedInstance()
    try session.setCategory(.playback)
    try session.setActive(true)
    let player = try AVAudioPlayer(contentsOf: URL(fileURLWithPath: path))
    player.delegate = self
    player.currentTime = Double(fromMs) / 1000
    player.play()
    self.player = player
    self.id = id
  }

  func stop() {
    guard let player else { return }
    player.stop()
    forget()
    try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
  }

  func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
    stop()
  }

  private func forget() {
    player = nil
    id = nil
  }
}

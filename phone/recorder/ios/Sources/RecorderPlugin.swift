import AVFAudio
import Tauri
import UIKit
import UserNotifications

struct StartArgs: Decodable {
  let folder: String
  let beep: Bool
}

struct ShareArgs: Decodable {
  let path: String
}

struct PlayArgs: Decodable {
  let path: String
  let id: String
  let fromMs: UInt64
}

struct PageArgs: Decodable {
  let url: String
}

struct AwakeArgs: Decodable {
  let on: Bool
}

struct Allowed: Encodable {
  let microphone: Bool
  let notifications: Bool
}

struct PlayerState: Encodable {
  let id: String?
  let positionMs: UInt64
}

/// What `recorder/src/commands.rs` calls. Calls arrive on a thread of their own, never the main one.
class RecorderPlugin: Plugin, UNUserNotificationCenterDelegate {
  private let recorder = Recorder()
  private let player = Player()
  private var folder: String?

  override init() {
    super.init()
    UNUserNotificationCenter.current().delegate = self
    let center = NotificationCenter.default
    // Without a queue these run at once, before iOS goes on: it ends an app that uses the graphics chip after this.
    center.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: nil) { _ in
      Core.open(false)
    }
    center.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: nil) { _ in
      Core.open(true)
    }
  }

  @objc public func prepare(_ invoke: Invoke) {
    AVAudioApplication.requestRecordPermission { microphone in
      UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { notifications, _ in
        invoke.resolve(Allowed(microphone: microphone, notifications: notifications))
      }
    }
  }

  @objc public func startRecording(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(StartArgs.self)
    folder = args.folder
    leaveOutOfBackup(args.folder)
    guard args.beep || AVAudioApplication.shared.recordPermission == .granted else {
      invoke.reject("the microphone is not allowed", code: "microphone-off")
      return
    }
    DispatchQueue.main.sync { player.stop() }
    do {
      try recorder.start(useBeep: args.beep)
      invoke.resolve()
    } catch {
      invoke.reject("the microphone could not start", code: "microphone-busy")
    }
  }

  @objc public func resumeRecording(_ invoke: Invoke) {
    do {
      try recorder.resume()
      invoke.resolve()
    } catch {
      invoke.reject("the microphone is still in use", code: "microphone-busy")
    }
  }

  @objc public func stopRecording(_ invoke: Invoke) {
    recorder.stop()
    if let folder { leaveOutOfBackup(folder) }
    invoke.resolve()
  }

  @objc public func share(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(ShareArgs.self)
    DispatchQueue.main.async {
      guard let from = invoke.presentingViewController() else {
        invoke.reject("no window to show it in")
        return
      }
      let sheet = UIActivityViewController(activityItems: [URL(fileURLWithPath: args.path)], applicationActivities: nil)
      // Only an iPad needs to know where it comes from.
      sheet.popoverPresentationController?.sourceView = from.view
      sheet.popoverPresentationController?.sourceRect = CGRect(
        x: from.view.bounds.midX, y: from.view.bounds.midY, width: 0, height: 0)
      from.present(sheet, animated: true) { invoke.resolve() }
    }
  }

  @objc public func play(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(PlayArgs.self)
    DispatchQueue.main.async {
      do {
        try self.player.play(args.path, id: args.id, fromMs: args.fromMs)
        invoke.resolve()
      } catch {
        self.player.stop()
        invoke.reject("could not play: \((error as NSError).code)", code: "cannot-play")
      }
    }
  }

  @objc public func stopPlaying(_ invoke: Invoke) {
    DispatchQueue.main.async {
      self.player.stop()
      invoke.resolve()
    }
  }

  // Named after the Rust command; the property above is private.
  @objc(player:) public func playerState(_ invoke: Invoke) {
    DispatchQueue.main.async {
      invoke.resolve(PlayerState(id: self.player.id, positionMs: self.player.positionMs))
    }
  }

  @objc public func openSettings(_ invoke: Invoke) {
    DispatchQueue.main.async {
      if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
      invoke.resolve()
    }
  }

  @objc public func openPage(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(PageArgs.self)
    DispatchQueue.main.async {
      guard let url = URL(string: args.url) else { return invoke.reject("no address", code: "no-browser") }
      UIApplication.shared.open(url) { opened in
        if opened { invoke.resolve() } else { invoke.reject("the browser did not open", code: "no-browser") }
      }
    }
  }

  /// While a transcript is written, which stops when the screen locks.
  @objc public func stayAwake(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(AwakeArgs.self)
    DispatchQueue.main.async { UIApplication.shared.isIdleTimerDisabled = args.on }
    invoke.resolve()
  }

  /// Without this, nothing shows while the app is open, and the phone may be on the table with another page open.
  func userNotificationCenter(
    _ center: UNUserNotificationCenter, willPresent notification: UNNotification,
    withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void
  ) {
    done([.banner, .sound])
  }

  /// Recordings can be large and private, so they stay on this phone.
  private func leaveOutOfBackup(_ folder: String) {
    var url = URL(fileURLWithPath: folder, isDirectory: true)
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    do {
      try url.setResourceValues(values)
      url.removeAllCachedResourceValues()
      if try url.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup != true {
        Core.log("the recordings are not left out of the backup")
      }
    } catch {
      Core.log("could not leave the recordings out of the backup: \((error as NSError).code)")
    }
  }
}

@_cdecl("init_plugin_recorder")
public func initPlugin() -> Plugin {
  RecorderPlugin()
}

import UserNotifications

/// Tells about the recording while the phone is locked or another app is open.
enum Notify {
  private static let pausedId = "paused"

  /// Waits a few seconds, so that a short sound from the phone doesn't show it.
  static func paused() {
    show(pausedId, title: "Recording paused", text: "The phone needed the microphone. Tap to go on.", after: 3)
  }

  static func clearPaused() {
    let center = UNUserNotificationCenter.current()
    center.removePendingNotificationRequests(withIdentifiers: [pausedId])
    center.removeDeliveredNotifications(withIdentifiers: [pausedId])
  }

  static func about(_ notice: Core.Notice) {
    switch notice {
    case .taken, .notRecording: break
    case .micSilent:
      show("microphone", title: "No sound", text: "The microphone may be switched off. Open AfterWords to check.")
    case .lowDisk:
      show("disk", title: "Little space left", text: "The recording stops and is saved when the phone is full.")
    case .diskFull:
      show("ended", title: "Recording stopped", text: "The phone is full. What was recorded is saved.")
    case .timeLimit:
      show("ended", title: "Recording stopped", text: "It reached 8 hours, the longest AfterWords can use. It is saved.")
    case .fileError:
      show("ended", title: "Recording stopped", text: "The phone could not save more. What was saved until then is kept.")
    }
  }

  private static func show(_ id: String, title: String, text: String, after seconds: TimeInterval? = nil) {
    let content = UNMutableNotificationContent()
    content.title = title
    content.body = text
    content.sound = .default
    let trigger = seconds.map { UNTimeIntervalNotificationTrigger(timeInterval: $0, repeats: false) }
    UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: content, trigger: trigger))
  }
}

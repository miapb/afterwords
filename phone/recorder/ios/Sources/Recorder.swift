import AVFAudio
import UIKit

enum RecorderError: Error {
  case microphoneOff
  case microphoneBusy
}

/// Keeps the microphone running with the screen locked, through calls, alarms and headphones. Everything happens on
/// `queue`, except `SoundInput`, which runs where the phone delivers the sound.
final class Recorder {
  private let queue = DispatchQueue(label: "app.afterwords.phone.recorder")
  private let session = AVAudioSession.sharedInstance()

  private var engine: AVAudioEngine?
  private var beep: Beep?
  private var useBeep = false
  private var active = false
  private var paused = false
  /// The microphone is on again after a pause, but no sound has come yet.
  private var waitingForSound = false
  /// Goes up with every start, so that late news from an earlier microphone is ignored.
  private var round = 0
  private var lastSound: UInt64 = 0
  private var lastTry: UInt64 = 0
  private var nextTry: UInt64 = 0
  private var watch: DispatchSourceTimer?
  private var extraTime = UIBackgroundTaskIdentifier.invalid

  private static let second: UInt64 = 1_000_000_000

  init() {
    observe()
  }

  func start(useBeep: Bool) throws {
    try queue.sync {
      self.useBeep = useBeep
      do {
        try openMicrophone()
      } catch {
        Core.log("could not start: \((error as NSError).code)")
        closeMicrophone()
        try? session.setActive(false, options: .notifyOthersOnDeactivation)
        throw RecorderError.microphoneBusy
      }
      active = true
      paused = false
      waitingForSound = false
      startWatch()
    }
  }

  func stop() {
    queue.sync { end() }
  }

  /// The person asks to go on after a pause. Fails when the phone still needs the microphone.
  func resume() throws {
    try queue.sync {
      guard active, paused else { return }
      guard tryAgain() else { throw RecorderError.microphoneBusy }
    }
  }

  // MARK: The microphone

  private func openMicrophone() throws {
    closeMicrophone()
    round += 1
    let round = round
    lastTry = Core.now
    lastSound = Core.now
    let input = SoundInput { [weak self] notice in
      self?.queue.async { self?.heard(notice, round: round) }
    }
    if useBeep {
      beep = Beep(input: input)
      return
    }

    // Mixing lets sound from most other apps play on without ending the recording, and lets it go on by itself in the
    // background after a call. No Bluetooth: a headset would replace the phone's own microphone.
    try session.setCategory(.playAndRecord, mode: .default, options: [.mixWithOthers])
    // Works only when calls show as a banner, which is a setting on the phone.
    try? session.setPrefersNoInterruptionsFromSystemAlerts(true)
    try session.setActive(true)
    if let own = session.availableInputs?.first(where: { $0.portType == .builtInMic }) {
      try? session.setPreferredInput(own)
    }

    let engine = AVAudioEngine()
    self.engine = engine
    let microphone = engine.inputNode
    // Without a microphone the format is empty, and a tap on it would end the app.
    let format = microphone.outputFormat(forBus: 0)
    guard format.sampleRate > 0, format.channelCount > 0 else { throw RecorderError.microphoneBusy }
    // Without a format it takes the one of that moment; another one than the microphone's would end the app.
    microphone.installTap(onBus: 0, bufferSize: AVAudioFrameCount(format.sampleRate / 10), format: nil) {
      buffer, time in input.receive(buffer, at: time)
    }
    engine.prepare()
    try engine.start()
    Core.log("microphone on, \(Int(format.sampleRate)) Hz, \(format.channelCount) channels")
  }

  private func closeMicrophone() {
    beep = nil
    if let engine {
      engine.inputNode.removeTap(onBus: 0)
      engine.stop()
    }
    engine = nil
  }

  private func heard(_ notice: Core.Notice, round: Int) {
    guard active, round == self.round else { return }
    lastSound = Core.now
    if waitingForSound {
      waitingForSound = false
      Notify.clearPaused()
      giveBackExtraTime()
    }
    guard notice != .taken else { return }
    Notify.about(notice)
    if notice.ended { end() }
  }

  private func end() {
    guard active else { return }
    active = false
    paused = false
    waitingForSound = false
    watch?.cancel()
    watch = nil
    closeMicrophone()
    try? session.setActive(false, options: .notifyOthersOnDeactivation)
    Notify.clearPaused()
    giveBackExtraTime()
  }

  // MARK: Pauses

  /// The phone took the microphone: a call, an alarm, Siri or another app.
  private func pause(_ reason: String, tryAgainAfter seconds: UInt64 = 5) {
    guard active, !paused else { return }
    Core.log("paused: \(reason)")
    paused = true
    // A microphone that starts without giving sound, again and again, is told about only once.
    let alreadyTold = waitingForSound
    waitingForSound = false
    closeMicrophone()
    Core.pause()
    // Set up at once, because the phone may put the app to sleep any moment. It is taken away if recording goes on.
    if !alreadyTold { Notify.paused() }
    askForExtraTime()
    nextTry = Core.now + seconds * Self.second
  }

  @discardableResult
  private func tryAgain() -> Bool {
    guard active, paused else { return false }
    do {
      try openMicrophone()
    } catch {
      Core.log("could not go on: \((error as NSError).code)")
      closeMicrophone()
      nextTry = Core.now + 5 * Self.second
      return false
    }
    paused = false
    // The notification stays until sound really arrives: the phone may put the app to sleep before that.
    waitingForSound = true
    return true
  }

  /// The microphone stopped by itself, for example because headphones were put on. What is missed is counted as lost.
  private func reopen(_ reason: String) {
    guard active, !paused else { return }
    Core.log("starting the microphone again: \(reason)")
    let heardAt = lastSound
    do {
      try openMicrophone()
    } catch {
      Core.log("could not start again: \((error as NSError).code)")
      // At once, because without a microphone the phone may put the app to sleep any moment.
      pause("the microphone did not start again", tryAgainAfter: 1)
    }
    lastSound = heardAt
  }

  /// Looks every second whether sound still arrives. The phone doesn't always say when it stops.
  private func startWatch() {
    let timer = DispatchSource.makeTimerSource(queue: queue)
    timer.schedule(deadline: .now() + 1, repeating: 1)
    timer.setEventHandler { [weak self] in self?.look() }
    timer.resume()
    watch = timer
  }

  private func look() {
    let now = Core.now
    if paused {
      if now >= nextTry { tryAgain() }
      return
    }
    let sinceTry = now - min(lastTry, now)
    let quiet = now - min(lastSound, now)
    if quiet > 10 * Self.second {
      pause("no sound arrives")
    } else if quiet > 2 * Self.second, sinceTry > 2 * Self.second {
      reopen("no sound arrives")
    }
  }

  private func askForExtraTime() {
    guard extraTime == .invalid else { return }
    extraTime = UIApplication.shared.beginBackgroundTask(withName: "recording paused") { [weak self] in
      self?.queue.async { self?.giveBackExtraTime() }
    }
  }

  private func giveBackExtraTime() {
    guard extraTime != .invalid else { return }
    UIApplication.shared.endBackgroundTask(extraTime)
    extraTime = .invalid
  }

  // MARK: News from the phone

  private func observe() {
    if #available(iOS 27, *) {
      on(AVAudioSession.didBecomeInactiveNotification) { recorder, note in
        let context = note.userInfo?[AVAudioSession.deactivationContextKey] as? AVAudioSession.DeactivationContext
        if let context, context.source == .app { return }
        recorder.pause("interrupted")
      }
      on(AVAudioSession.resumptionRecommendationNotification) { recorder, _ in recorder.tryAgain() }
    } else {
      on(AVAudioSession.interruptionNotification) { recorder, note in
        let type = (note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt)
          .flatMap(AVAudioSession.InterruptionType.init(rawValue:))
        // A recording goes on also when the phone does not recommend it: that is meant for music.
        if type == .began { recorder.pause("interrupted") } else { recorder.tryAgain() }
      }
    }
    on(.AVAudioEngineConfigurationChange) { recorder, note in
      // It has stopped by then. One that still runs was started again already.
      guard let engine = recorder.engine, note.object as? AVAudioEngine === engine, !engine.isRunning else { return }
      recorder.reopen("another sound device")
    }
    on(AVAudioSession.mediaServicesWereResetNotification) { recorder, _ in
      recorder.reopen("the phone's sound was reset")
    }
    on(UIApplication.didBecomeActiveNotification) { recorder, _ in recorder.tryAgain() }
  }

  private func on(_ name: Notification.Name, _ act: @escaping (Recorder, Notification) -> Void) {
    NotificationCenter.default.addObserver(forName: name, object: nil, queue: nil) { [weak self] note in
      guard let self else { return }
      self.queue.async { act(self, note) }
    }
  }
}

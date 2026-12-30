import AVFAudio

/// A beep every second in place of the microphone, for the test in the simulator. It takes the same way as real sound.
final class Beep {
  private static let rate = 48_000.0
  private static let frames = 4_800

  private let timer = DispatchSource.makeTimerSource(queue: DispatchQueue(label: "app.afterwords.phone.beep"))
  private let format = AVAudioFormat(standardFormatWithSampleRate: Beep.rate, channels: 1)!
  private let started = mach_absolute_time()
  private var sent = 0

  init(input: SoundInput) {
    timer.schedule(deadline: .now() + 0.1, repeating: 0.1)
    timer.setEventHandler { [weak self] in self?.send(to: input) }
    timer.resume()
  }

  deinit {
    timer.cancel()
  }

  private func send(to input: SoundInput) {
    let passed = AVAudioTime.seconds(forHostTime: mach_absolute_time() - started)
    // A timer can come late; a microphone would still have heard everything.
    while Double(sent + Self.frames) / Self.rate <= passed {
      guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(Self.frames)) else { return }
      buffer.frameLength = AVAudioFrameCount(Self.frames)
      let samples = buffer.floatChannelData![0]
      for frame in 0..<Self.frames {
        let at = sent + frame
        // A tenth of a second of 1 kHz at each whole second, three tenths at every tenth, as `scripts/check_beeps.py`
        // expects. Otherwise a very soft hum: a real room is never silent.
        let second = at / Int(Self.rate)
        let beeps = at % Int(Self.rate) < Self.frames * (second % 10 == 0 ? 3 : 1)
        let loudness = beeps ? 0.5 : 0.001
        samples[frame] = Float(loudness * sin(2 * .pi * 1_000 * Double(at) / Self.rate))
      }
      let host = started + AVAudioTime.hostTime(forSeconds: Double(sent) / Self.rate)
      sent += Self.frames
      input.receive(buffer, at: AVAudioTime(hostTime: host))
    }
  }
}

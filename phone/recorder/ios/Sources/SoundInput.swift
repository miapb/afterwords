import AVFAudio

/// Turns the microphone's sound into what the file holds, 16 kHz in one channel, and hands it over with the time
/// it was captured. One lives as long as one start of the microphone.
final class SoundInput {
  private static let target = AVAudioFormat(
    commonFormat: .pcmFormatInt16, sampleRate: 16_000, channels: 1, interleaved: true)!

  private var converter: AVAudioConverter?
  private var complained = false
  private let onNotice: (Core.Notice) -> Void

  init(onNotice: @escaping (Core.Notice) -> Void) {
    self.onNotice = onNotice
  }

  func receive(_ buffer: AVAudioPCMBuffer, at time: AVAudioTime) {
    let duration = UInt64(Double(buffer.frameLength) / buffer.format.sampleRate * 1e9)
    // Sound that could not be used is not reported, so that the recorder starts the microphone again, or says so.
    if let notice = send(buffer, at: Self.captured(time, duration: duration), duration: duration) { onNotice(notice) }
  }

  private func send(_ buffer: AVAudioPCMBuffer, at: UInt64, duration: UInt64) -> Core.Notice? {
    if converter?.inputFormat != buffer.format {
      converter = AVAudioConverter(from: buffer.format, to: Self.target)
      converter?.downmix = true
    }
    let room = AVAudioFrameCount(Double(buffer.frameLength) * 16_000 / buffer.format.sampleRate) + 64
    guard let converter, let out = AVAudioPCMBuffer(pcmFormat: Self.target, frameCapacity: room) else {
      complain("no converter from \(buffer.format.sampleRate) Hz, \(buffer.format.channelCount) channels")
      return nil
    }
    var given = false
    var error: NSError?
    let status = converter.convert(to: out, error: &error) { _, state in
      // "Later" and not "the end", so that the converter goes on smoothly with the next piece.
      state.pointee = given ? .noDataNow : .haveData
      defer { given = true }
      return given ? nil : buffer
    }
    guard status != .error, let samples = out.int16ChannelData?[0] else {
      complain("could not convert: \(error?.code ?? 0)")
      return nil
    }
    return Core.push(samples, count: Int(out.frameLength), at: at, duration: duration)
  }

  /// Once is enough: this can happen ten times a second.
  private func complain(_ text: String) {
    if !complained { Core.log(text) }
    complained = true
  }

  /// The phone gives times on a clock that stops while it sleeps. What lies between then and now is the same on both.
  private static func captured(_ time: AVAudioTime, duration: UInt64) -> UInt64 {
    let now = Core.now
    guard time.isHostTimeValid else { return now - duration }
    let awake = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)
    let start = UInt64(AVAudioTime.seconds(forHostTime: time.hostTime) * 1e9)
    return now - min(awake > start ? awake - start : 0, now)
  }
}

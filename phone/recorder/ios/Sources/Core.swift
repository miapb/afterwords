import Foundation

// The shared Rust code in `recorder/src/ffi.rs`, which writes the file.

@_silgen_name("aw_recorder_push")
private func corePush(_ samples: UnsafePointer<Int16>?, _ count: Int, _ at: UInt64, _ duration: UInt64) -> Int32
@_silgen_name("aw_recorder_pause")
private func corePause(_ at: UInt64)
@_silgen_name("aw_recorder_now")
private func coreNow() -> UInt64
@_silgen_name("aw_recorder_log")
private func coreLog(_ text: UnsafePointer<CChar>)
@_silgen_name("aw_recorder_open")
private func coreOpen(_ open: Bool)

enum Core {
  /// The same numbers as `code` in `ffi.rs`.
  enum Notice: Int32 {
    case taken = 0
    case micSilent = 1
    case lowDisk = 2
    case diskFull = 3
    case timeLimit = 4
    case fileError = 5
    case notRecording = 6

    var ended: Bool { rawValue >= Notice.diskFull.rawValue }
  }

  static func push(_ samples: UnsafePointer<Int16>?, count: Int, at: UInt64, duration: UInt64) -> Notice {
    Notice(rawValue: corePush(samples, count, at, duration)) ?? .notRecording
  }

  static func pause() { corePause(coreNow()) }

  /// Nanoseconds on the clock that goes on while the phone sleeps.
  static var now: UInt64 { coreNow() }

  /// The app is on the screen again, or not any more. The last waits until nothing uses the graphics chip.
  static func open(_ open: Bool) { coreOpen(open) }

  /// Never pass sound, names or the name of a recording.
  static func log(_ text: String) { coreLog(text) }
}

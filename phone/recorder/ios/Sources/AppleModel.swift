import FoundationModels
import Tauri
import UIKit

struct AskArgs: Decodable {
  let instructions: String
  let text: String
}

struct ModelState: Encodable {
  let state: String
  var context = 0
  var system = ""
}

struct Written: Encodable {
  var text: String?
  var error: String?
  var tokens: Int?
  let seconds: Double
  let heat: Int
  let battery: Float
}

/// The model of Apple Intelligence, for the trial in issue 744. It runs on this iPhone and sends nothing.
@available(iOS 26.0, *)
enum AppleModel {
  // A meeting may be about anything; this lets the model retell it.
  static let model = SystemLanguageModel(useCase: .general, guardrails: .permissiveContentTransformations)

  static func write(_ args: AskArgs) async -> (text: String?, error: String?, tokens: Int?) {
    var tokens: Int?
    if #available(iOS 26.4, *) { tokens = try? await model.tokenCount(for: Prompt(args.instructions + args.text)) }
    do {
      // Each answer starts from nothing, so that the room is not used up by earlier ones.
      let session = LanguageModelSession(model: model, instructions: args.instructions)
      return (try await session.respond(to: args.text).content, nil, tokens)
    } catch {
      // The name of the case. The whole error can hold what was asked.
      let name = Mirror(reflecting: error).children.first?.label
      return (nil, name ?? "\(type(of: error)) \((error as NSError).code)", tokens)
    }
  }
}

extension RecorderPlugin {
  @objc public func modelState(_ invoke: Invoke) {
    guard #available(iOS 26.0, *) else { return invoke.resolve(ModelState(state: "too old")) }
    var found = ModelState(state: "\(AppleModel.model.availability)", context: 4096)
    if #available(iOS 26.4, *) { found.context = AppleModel.model.contextSize }
    found.system = ProcessInfo.processInfo.operatingSystemVersionString
    invoke.resolve(found)
  }

  @objc public func askModel(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(AskArgs.self)
    guard #available(iOS 26.0, *) else { return invoke.reject("no model", code: "no-model") }
    Task {
      let began = Date()
      let answer = await AppleModel.write(args)
      let battery = await MainActor.run {
        UIDevice.current.isBatteryMonitoringEnabled = true
        return UIDevice.current.batteryLevel
      }
      invoke.resolve(
        Written(
          text: answer.text, error: answer.error, tokens: answer.tokens, seconds: Date().timeIntervalSince(began),
          heat: ProcessInfo.processInfo.thermalState.rawValue, battery: battery))
    }
  }
}

import Foundation

// COPIES / FILL THE PLATE (hub: `POST /v1/adapt/copies`, hub/printerpilot_hub/adapt/copies.py).
//
// The hub lays the copies out inside the printer's own bed and hands back a new plate; nothing is sliced and nothing goes near a
// printer.

/// Body of `POST /v1/adapt/copies`. Exactly one of `count` / `fill` is sent. A file the customer was shown PREPARED is named by
/// `adaptJob` (the hub swaps the file the later slice will use); any other 3MF or STL on the hub is named by `path` and
/// needs a `printer`, whose bed it is laid out for.
struct CopiesRequest: Encodable, Equatable {
    var adaptJob: String? = nil
    var path: String? = nil
    var printer: String? = nil
    var count: Int? = nil
    var fill: Bool? = nil
    var gapMm: Double? = nil
    /// The size to write the copies at, as a factor of the file's own (nil is as authored). Only a `path` request takes it.
    var scale: Double? = nil
}

/// What the hub answers when the copies fit. `path` is the new plate for a `path` request (a job keeps its id).
struct CopiesResult: Decodable, Equatable {
    var placed: Int
    var maxFit: Int? = nil
    var path: String? = nil
    var headline: String? = nil
    var filled: Bool? = nil
    var reset: Bool? = nil
    var gapMm: Double? = nil
    var setSizeMm: [Double]? = nil
    var bedMm: [Double]? = nil
    var keptClear: [String]? = nil
    /// Where each copy sits and the usable plate, for drawing (`POST /v1/adapt/copies` returns them since the fits route; older hubs omit).
    var layout: [FitsPlacement]? = nil
    var bed: FitsBed? = nil
}

/// The hub said no, in plain words. `maxFit` is how many DO fit, when the refusal was "too many".
struct CopiesFailure: LocalizedError, Equatable {
    var status: Int
    var reason: String
    var fix: String
    var maxFit: Int?
    var message: String { [reason, fix].filter { !$0.isEmpty }.joined(separator: " ") }
    /// So a screen that shows any error by its description shows the hub's sentence, never "(PrinterPilot.CopiesFailure error 1.)".
    var errorDescription: String? { message.isEmpty ? "Your Mac could not do that." : message }
}

extension HTTPHubClient {
    /// Shared by the direct and the relay client. 404 with no reason is an OLDER HUB (no such route), which stays
    /// `HubError.notFound` so the screen can hide the control instead of showing an error.
    static func copiesResult(status: Int, data: Data) throws -> Data {
        switch status {
        case 200..<300: return data
        case 401, 403: throw HubError.unauthorized
        default:
            struct Words: Decodable { var reason: String?; var fix: String?; var maxFit: Int? }
            let w = try? HubCoding.makeDecoder().decode(Words.self, from: data)
            if status == 404, w?.reason == nil { throw HubError.notFound }
            throw CopiesFailure(status: status, reason: w?.reason ?? "The hub could not do that (error \(status)).",
                                fix: w?.fix ?? "", maxFit: w?.maxFit)
        }
    }
}

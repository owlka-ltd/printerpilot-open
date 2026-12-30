import Foundation

// Making a model with Meshy (docs/HUB-API-CONTRACT.md, "Meshy"). Shapes are copied from hub/printerpilot_hub/meshy.py
// (`Job.to_dict`) and meshcheck.py (`evaluate`).
//
// MESHY RUNS ONLY ON A KEY THE HUB ALREADY HOLDS, and the phone never sees, sends or asks for one. A customer is never asked for
// an API key - (hard rule). The key is the owner's, set on the hub out of band, or a future Owlka-held account; whether Owlka
// pays for a shared Meshy account is the user's later money decision. (Superseded history: he had said, and the phone used to
// ask for the key. That stance is gone.)

/// One thing the hub measured about the generated model, in the hub's own words.
struct MeshyCheck: Codable, Hashable, Identifiable, Sendable {
    /// pass | warn | fail | unknown -- the CAD engine's four answers. `unknown` is "could not measure", never a pass.
    var status: String
    var check: String
    var sentence: String
    var id: String { check }
}

/// Will it print? `summary` is the hub's one-paragraph answer; `checks` are the lines behind it.
struct MeshyPrintability: Codable, Hashable, Sendable {
    var ready: Bool
    var summary: String
    var checks: [MeshyCheck]
    /// Set when no printer was named, so the bed could not be checked.
    var bedNote: String?
    var measured: Measured?

    /// What the screen leads with. NOT simply `ready`: the hub reports `ready: false` both when something will not print and
    /// when it merely could not tell (no printer named, so no bed to fit it to), and "needs work" is the wrong thing to say
    /// about the second. The cases are the CAD engine's own: a failed check blocks, and no checks at all means the file
    /// could not be read.
    enum Verdict: Equatable { case blocked, couldNotCheck, nothingFound }

    var verdict: Verdict {
        if checks.isEmpty { return .couldNotCheck }
        if checks.contains(where: { $0.status == "fail" }) { return .blocked }
        return .nothingFound
    }

    struct Measured: Codable, Hashable, Sendable {
        var sizeMm: [Double]
        var triangles: Int
        var volumeCm3: Double
    }
}

/// Why a job failed. `meshySaid` is Meshy's own words, unchanged, and empty when Meshy said nothing: the app shows it in
/// quotes under the hub's sentence and never rewrites it.
struct MeshyJobError: Codable, Hashable, Sendable {
    var reason: String
    var fix: String
    var meshySaid: String
}

/// `POST /v1/meshy/generate`, `GET /v1/meshy/jobs/{id}`.
struct MeshyJob: Codable, Hashable, Identifiable, Sendable {
    var id: String
    /// running | done | failed
    var state: String
    /// starting | queued | generating | downloading | checking | done | failed
    var stage: String
    /// What is happening right now, in a sentence the screen shows as it is.
    var message: String
    var prompt: String
    /// Meshy's own percentage while it builds the shape; nil when it has not said.
    var progress: Int?
    var credits: Int?
    /// Seconds since the job began, as the hub counts them.
    var elapsedS: Int
    var meshyTaskId: String?
    /// The Library entry, once it has landed there.
    var libraryId: String?
    var printability: MeshyPrintability?
    var error: MeshyJobError?

    var isRunning: Bool { state == "running" }
    var isDone: Bool { state == "done" }
    var isFailed: Bool { state == "failed" }
}

/// A refusal from a Meshy route. `reason` and `fix` are the hub's words and `meshySaid` is Meshy's, each shown as it is.
struct MeshyFailure: Error, Equatable {
    var status: Int
    var reason: String
    var fix: String
    var meshySaid: String

    var message: String { [reason, fix].filter { !$0.isEmpty }.joined(separator: " ") }
}

enum MeshyWire {
    /// What a Meshy route's status means. A 401 here is the HUB refusing the phone (not paired); the hub never uses 401
    /// for Meshy's own refusal of a key (it sends 422), so the two cannot be confused. A 404 with no words, or aiohttp's
    /// own "404: Not Found", is a hub WITHOUT these routes; a 404 with the hub's reason is a real answer.
    static func result(status: Int, data: Data) throws -> Data {
        switch status {
        case 200..<300: return data
        case 401, 403: throw HubError.unauthorized
        default:
            let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            let reason = obj?["reason"] as? String
            if status == 404, reason == nil || reason?.hasPrefix("404") == true { throw HubError.notFound }
            throw MeshyFailure(status: status, reason: reason ?? "The hub could not do that (error \(status)).",
                               fix: (obj?["fix"] as? String) ?? "", meshySaid: (obj?["meshy_said"] as? String) ?? "")
        }
    }

    static func stored(from data: Data) throws -> Bool {
        struct Body: Decodable { var stored: Bool }
        return try HubCoding.decode(Body.self, from: data).stored
    }

    /// The `available` field of `GET /v1/meshy/jobs`, or nil when the hub does not send it (a hub from before the field).
    static func available(from data: Data) throws -> Bool? {
        struct Body: Decodable { var available: Bool? }
        return try HubCoding.decode(Body.self, from: data).available
    }
}

extension HubError {
    /// The words for any error a Meshy call can throw: the hub's own sentence where it gave one.
    static func meshyWords(_ error: Error) -> String {
        if let f = error as? MeshyFailure { return f.message }
        return (error as? HubError)?.message ?? error.localizedDescription
    }
}

/// How one check line is said. The four answers are the CAD engine's; `unknown` must never read as a pass.
enum MeshyCheckWords {
    static func label(_ status: String) -> String {
        switch status {
        case "pass": return "Fine"
        case "warn": return "Look at this"
        case "fail": return "Will not print"
        default: return "Not measured"
        }
    }
}

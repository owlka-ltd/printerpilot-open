import Foundation

// MARK: - "How many parts came out usable?"

/// The two numbers the customer gives for a finished print, and the rules on them. The hub refuses a total under 1 or a
/// usable count above it (422); this keeps the controls from offering what it would refuse. Pure, so it is tested.
struct UsablePartsEntry: Equatable {
    private(set) var attempted: Int
    private(set) var usable: Int

    /// Starts from what the hub already holds, else from one part and one usable: the ordinary single-part print.
    init(recordedUsable: Int?, recordedAttempted: Int?) {
        let total = max(1, recordedAttempted ?? max(1, recordedUsable ?? 1))
        attempted = total
        usable = min(max(0, recordedUsable ?? total), total)
    }

    mutating func setAttempted(_ n: Int) { attempted = max(1, min(n, 999)); usable = min(usable, attempted) }
    mutating func setUsable(_ n: Int) { usable = max(0, min(n, attempted)) }

    /// The question is only worth asking once the print has ended and the hub holds a record of it to attach the answer to.
    static func isOffered(attemptId: String?, outcome: RecordingOutcome) -> Bool {
        guard let id = attemptId, !id.isEmpty else { return false }
        switch outcome {
        case .finished, .stopped, .failed: return true
        case .recording, .notRecorded: return false
        }
    }

    /// What goes on the card, as a sentence the customer would say.
    var sentence: String { "\(usable) of \(attempted) usable" }
}

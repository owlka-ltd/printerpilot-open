import Foundation

// "How was the print?" and "why did it come out like that?" -- the hub's `/v1/prints/*` routes
// (hub/printerpilot_hub/howwasit.py, postprint.py). The hub has asked after every print; these are the shapes the phone
// reads. Every field here was read off the hub's own responses, not guessed.

struct PrintAskOption: Decodable, Equatable, Sendable {
    var id: String
    var label: String
}

/// One print the hub is waiting to hear about.
struct PrintAsk: Decodable, Identifiable, Equatable, Sendable {
    var printKey: String
    var printerId: String?
    var printerName: String?
    var file: String?
    /// The PRINTER's own word for how it ended (`success`, `failed`, `cancelled_by_user`...).
    var printerOutcome: String?
    /// `finished` (we do not know how it came out, so we ask) or `stopped` (the printer says it failed or was stopped, so
    /// we offer help instead of asking something we already know).
    var shape: String?
    var askedAt: Date?
    var answeredAt: Date?
    var rating: String?
    var note: String?
    var photoCount: Int?
    var title: String?
    var body: String?
    var options: [PrintAskOption]?
    /// The name to show for the print (see `PrintRun.displayName`); nil from an older hub.
    var displayName: String? = nil
    var displayDetail: String? = nil
    /// Which print this is about, so the card can show its picture, and when it ran. All nil from an older hub.
    var printId: String? = nil
    var startedAt: Date? = nil
    var endedAt: Date? = nil
    var durationS: Double? = nil
    /// The last camera frame of the print, when the hub kept one.
    var endPhotoUrl: String? = nil

    var id: String { printKey }
    var isStopped: Bool { shape == "stopped" }
}

/// `GET /v1/prints/asks`. A row the phone cannot read is skipped, not fatal: one odd row must not hide the other 71.
struct PrintAsksPage: Decodable, Equatable, Sendable {
    var asks: [PrintAsk]
    /// How many are waiting on the hub, whatever the cap on this page.
    var total: Int
    var photoPromise: String?

    private enum Keys: String, CodingKey { case asks, total, photoPromise }
    init(asks: [PrintAsk], total: Int, photoPromise: String?) { self.asks = asks; self.total = total; self.photoPromise = photoPromise }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        asks = try c.decode(LossyList<PrintAsk>.self, forKey: .asks).items
        total = (try? c.decode(Int.self, forKey: .total)) ?? asks.count
        photoPromise = try? c.decodeIfPresent(String.self, forKey: .photoPromise)
    }
}

/// `POST /v1/prints/asks/dismiss-older`: how many questions it closed and how many are still waiting. Their print records
/// are untouched.
struct DismissOlderResult: Decodable, Equatable, Sendable {
    var dismissed: Int
    var remaining: Int
}

/// `POST /v1/prints/{key}/answer`: the row as the hub now holds it.
struct PrintAskAnswer: Decodable, Equatable, Sendable {
    var printKey: String
    var rating: String?
    var note: String?
    var answeredAt: Date?
    var wantsHelp: Bool
    var photoPromise: String?
}

/// The failures the user named. The hub's `rating` only knows great / ok / poor / failed / dismissed, so a kind travels as plain
/// words at the front of the note, which the diagnosis reads as the customer's own description.
enum PrintProblem: String, CaseIterable, Identifiable, Sendable {
    case didntStick, spaghetti, layerShift, stringing, warping, underExtrusion, other
    var id: String { rawValue }

    var label: String {
        switch self {
        case .didntStick: return "Didn't stick"
        case .spaghetti: return "Spaghetti"
        case .layerShift: return "Layer shift"
        case .stringing: return "Stringing"
        case .warping: return "Warping"
        case .underExtrusion: return "Under-extrusion"
        case .other: return "Something else"
        }
    }

    /// The plain sentence the hub's diagnosis is given.
    var words: String {
        switch self {
        case .didntStick: return "the print did not stick to the bed"
        case .spaghetti: return "the print turned into spaghetti"
        case .layerShift: return "the layers shifted sideways"
        case .stringing: return "there is stringing"
        case .warping: return "the print warped or curled up"
        case .underExtrusion: return "the print is under-extruded, with gaps or thin walls"
        case .other: return "something else went wrong"
        }
    }

    /// `failed` when the print was wrecked, `poor` when it is usable but not good. The hub treats both as a request for help.
    var rating: String {
        switch self {
        case .didntStick, .spaghetti, .layerShift: return "failed"
        case .stringing, .warping, .underExtrusion, .other: return "poor"
        }
    }
}

enum HowWasItWire {
    static let good = "great"
    static let dismissed = "dismissed"

    /// What goes in the hub's `note`: the kind in plain words, then whatever he typed.
    static func note(problem: PrintProblem, text: String) -> String {
        let typed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let head = "Problem: \(problem.words)."
        return typed.isEmpty ? head : "\(head) \(typed)"
    }
}

/// `POST /v1/prints/{key}/diagnose`. Only causes the hub could tie to something it recorded reach the phone; the ones it
/// could not are `not_shown` on the wire and are deliberately not decoded here.
struct PrintDiagnosis: Decodable, Equatable, Sendable {
    struct Evidence: Decodable, Equatable, Sendable {
        var ref: String?
        var label: String?
        var quote: String?
    }
    struct Cause: Decodable, Equatable, Sendable, Identifiable {
        var cause: String
        var confidence: String?
        var howSure: String?
        var evidence: [Evidence]?
        var whatToChange: String?
        var id: String { cause }
    }
    struct NotSeen: Decodable, Equatable, Sendable {
        var what: String?
        var why: String?
    }
    struct Looked: Decodable, Equatable, Sendable {
        var lookedAt: [String]?
        var couldNotSee: [NotSeen]?
    }
    var answered: Bool
    var causes: [Cause]
    var cannotTell: String?
    var nextStep: String?
    var evidence: Looked?

    private enum Keys: String, CodingKey { case answered, causes, cannotTell, nextStep, evidence }
    init(answered: Bool, causes: [Cause], cannotTell: String? = nil, nextStep: String? = nil, evidence: Looked? = nil) {
        self.answered = answered; self.causes = causes; self.cannotTell = cannotTell; self.nextStep = nextStep; self.evidence = evidence
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Keys.self)
        answered = (try? c.decode(Bool.self, forKey: .answered)) ?? false
        causes = try c.decodeIfPresent([Cause].self, forKey: .causes) ?? []
        cannotTell = try? c.decodeIfPresent(String.self, forKey: .cannotTell)
        nextStep = try? c.decodeIfPresent(String.self, forKey: .nextStep)
        evidence = try? c.decodeIfPresent(Looked.self, forKey: .evidence)
    }
}

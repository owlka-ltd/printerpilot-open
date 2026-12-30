import Foundation

/// What the hub's print ledger holds about ONE attempt (`GET /v1/ledger/attempts`).
///
/// Every field is optional on purpose. The ledger records only what it was told, and a print made before a
/// field existed has no value for it: `nil` here means "the hub never recorded this", never zero and never
/// "unknown". `JobDetailBuilder` is the one place that turns this into screen rows, and it drops what is nil.
struct LedgerAttempt: Decodable, Equatable, Identifiable {
    var attemptId: String
    var printerId: String
    var startedAt: Date
    var endedAt: Date?
    /// The ledger's own outcome words (`success`, `partial`, `failed`, `cancelled_by_user`,
    /// `cancelled_by_printer`, `unknown`). Never shown raw: `JobDetailWords.outcome` maps them.
    var outcome: String?
    var source: String?
    /// Which driver ran this print -- `moonraker`, `bambu` and so on. The hub has always sent it and
    /// the app never read it. It is here because **it is the only thing that says where the nozzle
    /// size came from**: on Klipper that number is whatever the owner typed into the printer's config,
    /// so it is wrong the moment a nozzle is swapped without editing it. See `JobDetailWords.nozzle`.
    var family: String?
    var brand: String?
    var model: String?
    var variant: String?
    var firmwareVersion: String?
    var nozzleDiameter: Double?
    var nozzleType: String?
    /// Why the nozzle fields are empty, when they are: `captured`, `unsupported`, `unreachable`, `failed`, `ambiguous`
    /// (the printer answered but gave no single nozzle: mixed diameters on a toolchanger, or neither a diameter nor a type) or `not_recorded`. See `JobDetailWords.nozzleStatus`.
    var nozzleStatus: String?
    var chamberTempAtStart: Double?
    var ambientIfKnown: Double?
    var usableObjects: Int?
    var attemptedObjects: Int?
    var failureClass: String?
    var failureDetail: String?
    var failedAtLayer: Int?
    var failedAtHeightMm: Double?
    /// How far into the print it failed, in seconds, as the PRINTER's own print clock read when it reported the error.
    /// Nil for every older record and for any printer that keeps no print clock (the Bambu A1): never derived here.
    var failedAtElapsedS: Double?
    /// The printer's own word for how the print ended (`complete`, `cancelled`, `error`), or nil when none was reported.
    var endState: String?
    /// How that end became known: `printer` (seen live), `reconciled` (asked of the printer afterwards) or `not_observed`.
    var outcomeSource: String?
    var recordingId: String?
    var supersededBy: String?
    /// `captured`, `unsupported`, `unreachable`, `failed` or `not_recorded`. Five states; see `BedMeshRecord`.
    var bedMeshStatus: String?
    /// The file name the printer printed (`printer_file`), when the hub recorded one. Used to NAME a print in a list (the bed mesh
    /// "Compare with" menu); nil for an older record or a print the hub saw no file name for.
    var printerFile: String? = nil
    /// Fingerprint of the slicer settings the hub recorded for this print, and whether it did (`captured` and so on). Both nil
    /// for a print the hub holds no settings for. `GET /v1/ledger/attempts/{id}/settings` has the settings themselves.
    var settingsSha256: String?
    var settingsStatus: String?
    var orcaVersion: String?
    /// How many times a person had to touch something. The log below says when and what; an older hub sends only this.
    var interventions: Int?
    var interventionLog: [Intervention]?
    /// How many times the hub saw the print paused, and for how many seconds in all. Nil means an older hub never sent
    /// them; zero means it watched and there were none. The hub records WHEN and for how long; `pauseLog` carries WHY only where the printer said so or this hub sent the pause.
    var pauses: Int?
    var pausedS: Double?
    /// Each pause, with WHY when the hub recorded a reason. Nil means an older hub never sent it. `why` is `printer`
    /// (its own words are in `said`), `hub` (this hub sent the pause) or nil, which means NOBODY RECORDED A REASON and
    /// is never to be filled in by guessing.
    var pauseLog: [PauseRecord]?
    /// How many seconds of the paused time the hub could not see the printer for, and whether that is enough to
    /// matter. The hub decides "enough"; the clients only word it.
    var pausedUnwatchedS: Double?
    var pausedHasBlindSpot: Bool?
    var materials: [Material]
    var commands: [Command]
    var etaPredictions: [EtaPrediction]

    var id: String { attemptId }

    /// The hub says it holds the slicer settings this print was sliced with. A HINT to ask for them, not the settings.
    var hasRecordedSettings: Bool {
        if let st = settingsStatus { return st == "captured" }
        return !(settingsSha256 ?? "").isEmpty
    }

    struct Material: Decodable, Equatable {
        var slot: String?
        var type: String?
        var brand: String?
        var colour: String?
        var spoolId: String?
    }

    struct Command: Decodable, Equatable {
        var at: Date
        var action: String
        var args: [String: JSONScalar]?
        var stateBefore: String?
        var result: String?
    }

    struct EtaPrediction: Decodable, Equatable {
        var at: Date
        var predictedFinish: Date
        var method: String?
    }

    struct Intervention: Decodable, Equatable {
        var at: Date
        var kind: String?
    }

    struct PauseRecord: Decodable, Equatable {
        var at: Date
        var layer: Int?
        var why: String?
        var said: String?
    }

    private enum CodingKeys: String, CodingKey {
        case attemptId, printerId, startedAt, endedAt, outcome, source, family, brand, model, variant, firmwareVersion
        case nozzleDiameter, nozzleType, nozzleStatus, chamberTempAtStart, ambientIfKnown, usableObjects, attemptedObjects
        case failureClass, failureDetail, failedAtLayer, failedAtHeightMm, failedAtElapsedS, endState, outcomeSource, recordingId, supersededBy
        case bedMeshStatus, printerFile, settingsSha256, settingsStatus, blessedTuple, interventions, interventionLog, pauses, pausedS, pauseLog, pausedUnwatchedS, pausedHasBlindSpot, materials, commands, etaPredictions
    }
    private enum TupleKeys: String, CodingKey { case orcaVersion }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        attemptId = try c.decode(String.self, forKey: .attemptId)
        printerId = try c.decode(String.self, forKey: .printerId)
        startedAt = try c.decode(Date.self, forKey: .startedAt)
        endedAt = try c.decodeIfPresent(Date.self, forKey: .endedAt)
        outcome = try c.decodeIfPresent(String.self, forKey: .outcome)
        source = try c.decodeIfPresent(String.self, forKey: .source)
        family = try c.decodeIfPresent(String.self, forKey: .family)
        brand = try c.decodeIfPresent(String.self, forKey: .brand)
        model = try c.decodeIfPresent(String.self, forKey: .model)
        variant = try c.decodeIfPresent(String.self, forKey: .variant)
        firmwareVersion = try c.decodeIfPresent(String.self, forKey: .firmwareVersion)
        nozzleDiameter = try c.decodeIfPresent(Double.self, forKey: .nozzleDiameter)
        nozzleType = try c.decodeIfPresent(String.self, forKey: .nozzleType)
        nozzleStatus = try c.decodeIfPresent(String.self, forKey: .nozzleStatus)
        chamberTempAtStart = try c.decodeIfPresent(Double.self, forKey: .chamberTempAtStart)
        ambientIfKnown = try c.decodeIfPresent(Double.self, forKey: .ambientIfKnown)
        usableObjects = try c.decodeIfPresent(Int.self, forKey: .usableObjects)
        attemptedObjects = try c.decodeIfPresent(Int.self, forKey: .attemptedObjects)
        failureClass = try c.decodeIfPresent(String.self, forKey: .failureClass)
        failureDetail = try c.decodeIfPresent(String.self, forKey: .failureDetail)
        failedAtLayer = try c.decodeIfPresent(Int.self, forKey: .failedAtLayer)
        failedAtHeightMm = try c.decodeIfPresent(Double.self, forKey: .failedAtHeightMm)
        failedAtElapsedS = try c.decodeIfPresent(Double.self, forKey: .failedAtElapsedS)
        endState = try c.decodeIfPresent(String.self, forKey: .endState)
        outcomeSource = try c.decodeIfPresent(String.self, forKey: .outcomeSource)
        recordingId = try c.decodeIfPresent(String.self, forKey: .recordingId)
        supersededBy = try c.decodeIfPresent(String.self, forKey: .supersededBy)
        bedMeshStatus = try c.decodeIfPresent(String.self, forKey: .bedMeshStatus)
        printerFile = c.decodeIfPresentSafe(String.self, forKey: .printerFile)
        settingsSha256 = c.decodeIfPresentSafe(String.self, forKey: .settingsSha256)
        settingsStatus = c.decodeIfPresentSafe(String.self, forKey: .settingsStatus)
        if c.contains(.blessedTuple), let t = try? c.nestedContainer(keyedBy: TupleKeys.self, forKey: .blessedTuple) {
            orcaVersion = t.decodeIfPresentSafe(String.self, forKey: .orcaVersion)
        } else {
            orcaVersion = nil
        }
        interventions = try c.decodeIfPresent(Int.self, forKey: .interventions)
        interventionLog = try c.decodeIfPresent([Intervention].self, forKey: .interventionLog)
        pauses = try c.decodeIfPresent(Int.self, forKey: .pauses)
        pausedS = try c.decodeIfPresent(Double.self, forKey: .pausedS)
        pauseLog = try c.decodeIfPresent([PauseRecord].self, forKey: .pauseLog)
        pausedUnwatchedS = try c.decodeIfPresent(Double.self, forKey: .pausedUnwatchedS)
        pausedHasBlindSpot = try c.decodeIfPresent(Bool.self, forKey: .pausedHasBlindSpot)
        materials = try c.decodeIfPresent([Material].self, forKey: .materials) ?? []
        commands = try c.decodeIfPresent([Command].self, forKey: .commands) ?? []
        etaPredictions = try c.decodeIfPresent([EtaPrediction].self, forKey: .etaPredictions) ?? []
    }

    init(attemptId: String, printerId: String, startedAt: Date, endedAt: Date? = nil, outcome: String? = nil,
         source: String? = nil, family: String? = nil, brand: String? = nil, model: String? = nil, variant: String? = nil,
         firmwareVersion: String? = nil, nozzleDiameter: Double? = nil, nozzleType: String? = nil, nozzleStatus: String? = nil,
         chamberTempAtStart: Double? = nil, ambientIfKnown: Double? = nil, usableObjects: Int? = nil,
         attemptedObjects: Int? = nil, failureClass: String? = nil, failureDetail: String? = nil,
         failedAtLayer: Int? = nil, failedAtHeightMm: Double? = nil, failedAtElapsedS: Double? = nil,
         endState: String? = nil, outcomeSource: String? = nil, recordingId: String? = nil,
         supersededBy: String? = nil, bedMeshStatus: String? = nil, settingsSha256: String? = nil, settingsStatus: String? = nil, orcaVersion: String? = nil,
         interventions: Int? = nil, interventionLog: [Intervention]? = nil, pauses: Int? = nil, pausedS: Double? = nil, pauseLog: [PauseRecord]? = nil,
         pausedUnwatchedS: Double? = nil, pausedHasBlindSpot: Bool? = nil, materials: [Material] = [],
         commands: [Command] = [], etaPredictions: [EtaPrediction] = []) {
        self.attemptId = attemptId; self.printerId = printerId; self.startedAt = startedAt; self.endedAt = endedAt
        self.outcome = outcome; self.source = source; self.family = family; self.brand = brand; self.model = model; self.variant = variant
        self.firmwareVersion = firmwareVersion; self.nozzleDiameter = nozzleDiameter; self.nozzleType = nozzleType; self.nozzleStatus = nozzleStatus
        self.chamberTempAtStart = chamberTempAtStart; self.ambientIfKnown = ambientIfKnown
        self.usableObjects = usableObjects; self.attemptedObjects = attemptedObjects
        self.failureClass = failureClass; self.failureDetail = failureDetail; self.failedAtLayer = failedAtLayer
        self.failedAtHeightMm = failedAtHeightMm; self.failedAtElapsedS = failedAtElapsedS
        self.endState = endState; self.outcomeSource = outcomeSource; self.recordingId = recordingId; self.supersededBy = supersededBy
        self.bedMeshStatus = bedMeshStatus; self.settingsSha256 = settingsSha256; self.settingsStatus = settingsStatus; self.orcaVersion = orcaVersion; self.interventions = interventions
        self.interventionLog = interventionLog; self.pauses = pauses; self.pausedS = pausedS; self.pauseLog = pauseLog
        self.pausedUnwatchedS = pausedUnwatchedS; self.pausedHasBlindSpot = pausedHasBlindSpot; self.materials = materials; self.commands = commands
        self.etaPredictions = etaPredictions
    }
}

private extension KeyedDecodingContainer {
    /// A value that is missing, null, or the wrong type reads as absent rather than failing the whole attempt.
    func decodeIfPresentSafe<T: Decodable>(_ type: T.Type, forKey key: Key) -> T? {
        (try? decodeIfPresent(type, forKey: key)) ?? nil
    }
}

/// A JSON value that is a plain number, string or bool, for command arguments (`{"pct": 90}`).
enum JSONScalar: Decodable, Equatable {
    case number(Double), text(String), flag(Bool), other

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let b = try? c.decode(Bool.self) { self = .flag(b) }
        else if let n = try? c.decode(Double.self) { self = .number(n) }
        else if let s = try? c.decode(String.self) { self = .text(s) }
        else { self = .other }
    }

    var number: Double? { if case .number(let n) = self { return n }; return nil }
}

/// One print in the ledger, read ONLY for what the bed screen's "Compare" needs. Decodes four keys and skips the rest of
/// the record unread, which is the point: see `HubAPI.ledgerMeshIndex`.
struct LedgerMeshEntry: Decodable, Equatable {
    var attemptId: String
    var startedAt: Date
    var bedMeshStatus: String?
    var printerFile: String?
}

/// `GET /v1/ledger/attempts/{id}/bed-mesh`. ALWAYS answers for a known print, with `status` saying which of FIVE things
/// is true. `mesh` is present only for `captured`.
struct BedMeshRecord: Decodable, Equatable {
    var status: String
    var mesh: BedMesh?

    /// What the hub recorded, as a closed set. A word the app does not know reads as `.failed` (the hub did say
    /// something and we cannot read it), never as "flat" and never as "captured".
    enum State: Equatable { case captured, unsupported, unreachable, failed, notRecorded }

    var state: State {
        switch status {
        case "captured": return (mesh?.isUsable == true) ? .captured : .failed
        case "unsupported": return .unsupported
        case "unreachable": return .unreachable
        case "not_recorded": return .notRecorded
        default: return .failed
        }
    }
}

/// A list that keeps every element it can read. One attempt the app cannot decode (a field of a type it does not know)
/// must not make every other print's detail vanish.
struct LossyList<T: Decodable>: Decodable {
    var items: [T]

    /// Decodes nothing and so always succeeds, which is what advances the container past a bad element.
    private struct Skip: Decodable { init(from decoder: Decoder) throws {} }

    init(from decoder: Decoder) throws {
        var c = try decoder.unkeyedContainer()
        var out: [T] = []
        while !c.isAtEnd {
            if let v = try? c.decode(T.self) { out.append(v) } else { _ = try? c.decode(Skip.self) }
        }
        items = out
    }
}


/// The slicer settings one print was sliced with: `GET /v1/ledger/attempts/{id}/settings` answers
/// `{"attempt_id","settings":{orca_key: value},"count":n}`, and 404 with a reason when none were recorded.
///
/// PARSED BY HAND, not decoded: the hub's keys ARE Orca's snake_case names, and `HubCoding`'s snake-case strategy would rewrite
/// every dictionary key (`sparse_infill_density` -> `sparseInfillDensity`) and lose the name the settings are filed under.
struct PrintSettingsRecord: Equatable {
    var attemptId: String
    /// Orca key and the value as a person reads it, sorted by key.
    var settings: [Entry]
    /// What sliced the file, e.g. "OrcaSlicer 2.4.2". The hub's top-level `"slicer"` string; absent on older hubs (nil).
    var slicer: String? = nil
    struct Entry: Equatable, Identifiable { var key: String; var value: String; var id: String { key } }

    static func parse(_ data: Data) throws -> PrintSettingsRecord {
        guard let top = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let raw = top["settings"] as? [String: Any] else {
            throw HubError.decoding("The settings answer had no settings object.")
        }
        let entries = raw.map { Entry(key: $0.key, value: text($0.value)) }.sorted { $0.key < $1.key }
        let slicer = (top["slicer"] as? String).map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.flatMap { $0.isEmpty ? nil : $0 }
        return PrintSettingsRecord(attemptId: (top["attempt_id"] as? String) ?? "", settings: entries, slicer: slicer)
    }

    /// 1/0 flags are left as numbers (Orca writes `enable_support = 1`); a real boolean says yes/no; a list joins with commas.
    static func text(_ v: Any) -> String {
        switch v {
        case let s as String: return s
        case let n as NSNumber:
            if CFGetTypeID(n) == CFBooleanGetTypeID() { return n.boolValue ? "yes" : "no" }
            return n.stringValue
        case let a as [Any]: return a.map { text($0) }.joined(separator: ", ")
        case is NSNull: return ""
        default: return String(describing: v)
        }
    }
}

import Foundation

// SIZE VS HOW MANY FIT (hub: `POST /v1/adapt/size-table` and `POST /v1/adapt/size-estimate`, hub/printerpilot_hub/adapt/sizes.py).
//
// Two questions, because they cost very different amounts. HOW MANY FIT is geometry and comes back in a moment (the same packer
// as `/v1/adapt/fits`, once per size). HOW LONG AND HOW HEAVY is the slicer's own estimate for one piece, worked out in the
// background on the Mac and corrected against his past prints, so it is asked again until it is ready. Both are read-only:
// nothing is sent to a printer and nothing is kept from the slices.

/// Body of `POST /v1/adapt/size-table`: a model file on the hub, one printer, the sizes to count at (factors of the file's own).
struct SizeTableRequest: Encodable, Equatable {
    var path: String
    var printer: String
    var scales: [Double]? = nil
    /// The size the customer is at now, so the hub's headline compares with it.
    var scale: Double? = nil
    var gapMm: Double? = nil
}

struct SizeTableRow: Decodable, Equatable, Identifiable {
    var scale: Double
    var fits: Int
    /// The model's largest dimension at this size, mm.
    var largestMm: Double?
    var heightMm: Double?
    var footprintMm: [Double]?
    var id: Double { scale }

    init(scale: Double, fits: Int, largestMm: Double? = nil, heightMm: Double? = nil, footprintMm: [Double]? = nil) {
        self.scale = scale; self.fits = fits; self.largestMm = largestMm; self.heightMm = heightMm; self.footprintMm = footprintMm
    }
}

struct SizeTableAnswer: Decodable, Equatable {
    var printerId: String?
    var name: String?
    var rows: [SizeTableRow]
    var gapMm: Double?
    var scale: Double?
    /// "Shrinking to 90% fits 9 instead of 5. Growing to 110% still fits 5." One line, as the hub wrote it.
    var insight: String?
    /// Set (with no rows) when the hub does not know this printer's plate.
    var reason: String?

    init(printerId: String? = nil, name: String? = nil, rows: [SizeTableRow], gapMm: Double? = nil, scale: Double? = nil,
         insight: String? = nil, reason: String? = nil) {
        self.printerId = printerId; self.name = name; self.rows = rows; self.gapMm = gapMm; self.scale = scale
        self.insight = insight; self.reason = reason
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        printerId = try c.decodeIfPresent(String.self, forKey: .printerId)
        name = try c.decodeIfPresent(String.self, forKey: .name)
        rows = try c.decodeIfPresent([SizeTableRow].self, forKey: .rows) ?? []
        gapMm = try c.decodeIfPresent(Double.self, forKey: .gapMm)
        scale = try c.decodeIfPresent(Double.self, forKey: .scale)
        insight = try c.decodeIfPresent(String.self, forKey: .insight)
        reason = try c.decodeIfPresent(String.self, forKey: .reason)
    }
    private enum CodingKeys: String, CodingKey { case printerId, name, rows, gapMm, scale, insight, reason }
}

/// Body of `POST /v1/adapt/size-estimate`. Asking again with the same body is how the answer is waited for.
struct SizeEstimateRequest: Encodable, Equatable {
    var path: String
    var printer: String
    var scale: Double
    var scales: [Double]
}

/// About how long and how heavy ONE piece is at one size. `basis`: "history" (a past print of exactly this size), "calibrated"
/// (the slicer's curve corrected by a past print near this size), "slicer" (the curve), "rough" (a past print scaled, no slice).
struct SizeEstimateRow: Decodable, Equatable {
    var scale: Double
    var grams: Double?
    var seconds: Double?
    var basis: String?
    var calibrated: Bool
    /// Where the figure comes from, one phrase.
    var from: String?

    init(scale: Double, grams: Double?, seconds: Double?, basis: String?, calibrated: Bool = false, from: String? = nil) {
        self.scale = scale; self.grams = grams; self.seconds = seconds; self.basis = basis; self.calibrated = calibrated; self.from = from
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        scale = try c.decode(Double.self, forKey: .scale)
        grams = try c.decodeIfPresent(Double.self, forKey: .grams)
        seconds = try c.decodeIfPresent(Double.self, forKey: .seconds)
        basis = try c.decodeIfPresent(String.self, forKey: .basis)
        calibrated = try c.decodeIfPresent(Bool.self, forKey: .calibrated) ?? false
        from = try c.decodeIfPresent(String.self, forKey: .from)
    }
    private enum CodingKeys: String, CodingKey { case scale, grams, seconds, basis, calibrated, from }
}

struct SizeEstimateAnswer: Decodable, Equatable {
    /// "running" (ask again), "done", or "failed" (then `message` says why and any rows are from past prints alone).
    var state: String
    var message: String?
    var rows: [SizeEstimateRow]
    /// One honest sentence on how far off these have been.
    var accuracy: String?
    var sliceCount: Int?
    var historyCount: Int?

    init(state: String, message: String? = nil, rows: [SizeEstimateRow], accuracy: String? = nil, sliceCount: Int? = nil,
         historyCount: Int? = nil) {
        self.state = state; self.message = message; self.rows = rows; self.accuracy = accuracy
        self.sliceCount = sliceCount; self.historyCount = historyCount
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decodeIfPresent(String.self, forKey: .state) ?? "failed"
        message = try c.decodeIfPresent(String.self, forKey: .message)
        // The hub sends the rows as an object keyed by the size; the size is also inside each row, which is what is used.
        let keyed = try c.decodeIfPresent([String: SizeEstimateRow].self, forKey: .rows) ?? [:]
        rows = keyed.values.sorted { $0.scale < $1.scale }
        accuracy = try c.decodeIfPresent(String.self, forKey: .accuracy)
        sliceCount = try c.decodeIfPresent(Int.self, forKey: .sliceCount)
        historyCount = try c.decodeIfPresent(Int.self, forKey: .historyCount)
    }
    private enum CodingKeys: String, CodingKey { case state, message, rows, accuracy, sliceCount, historyCount }
}

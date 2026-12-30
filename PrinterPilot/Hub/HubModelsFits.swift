import Foundation

// HOW MANY FIT ON EACH PRINTER (hub: `POST /v1/adapt/fits`, hub/printerpilot_hub/adapt/fits.py).
//
// READ-ONLY. The hub lays the copies out on each printer's usable plate (the same packer `POST /v1/adapt/copies` uses, so
// "fits 9" here is "Fill the plate" there) and answers with the numbers AND the drawing. Nothing is sliced or written.
// `headline` is a sentence to show as written; this app does not re-word the hub's counts.

/// Body of `POST /v1/adapt/fits`: a model file by `path`, or a prepared file by `adaptJob` (answered for its one printer).
struct FitsRequest: Encodable, Equatable {
    var path: String? = nil
    var adaptJob: String? = nil
    var printers: [String]? = nil
    var gapMm: Double? = nil
    var scale: Double? = nil
}

/// One copy on the plate. `polygon` is its outline in plate millimetres, y up (the front of the bed is the small y).
struct FitsPlacement: Decodable, Equatable {
    var angle: Double
    var x: Double
    var y: Double
    var polygon: [[Double]]
}

/// An area of the plate that is kept clear (a purge strip, a camera), by the hub's own name for it.
struct FitsKeepOut: Decodable, Equatable {
    var what: String
    var polygon: [[Double]]
}

/// The usable plate: its outline, its size and what is kept clear.
struct FitsBed: Decodable, Equatable {
    var polygon: [[Double]]
    var sizeMm: [Double]
    var keptClear: [FitsKeepOut]

    init(polygon: [[Double]], sizeMm: [Double], keptClear: [FitsKeepOut] = []) {
        self.polygon = polygon; self.sizeMm = sizeMm; self.keptClear = keptClear
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        polygon = try c.decode([[Double]].self, forKey: .polygon)
        sizeMm = try c.decodeIfPresent([Double].self, forKey: .sizeMm) ?? []
        keptClear = try c.decodeIfPresent([FitsKeepOut].self, forKey: .keptClear) ?? []
    }
    private enum CodingKeys: String, CodingKey { case polygon, sizeMm, keptClear }
}

/// What a full plate would cost, ONLY ever from evidence (a kept print of this model). `seconds` is nil when only the weight
/// carries over from another printer. `basis` is one sentence saying where the figure comes from.
struct FitsEstimate: Decodable, Equatable {
    var grams: Double?
    var seconds: Double?
    var basis: String?
}

/// The hub's answer for one printer.
struct FitsPrinter: Decodable, Equatable, Identifiable {
    var printerId: String
    var name: String
    var fits: Int
    var layout: [FitsPlacement]
    /// nil when the hub does not know that printer's plate (then `reason` says so and `fits` is 0).
    var bed: FitsBed?
    var keptClear: [String]
    var gapMm: Double?
    var edgeMarginMm: Double?
    var estimate: FitsEstimate?
    var long: Bool
    var whyLong: String
    /// The most copies that stay under a day and one reel, when `long`.
    var suggest: Int?
    var reason: String?
    var id: String { printerId }

    init(printerId: String, name: String, fits: Int, layout: [FitsPlacement] = [], bed: FitsBed? = nil, keptClear: [String] = [],
         gapMm: Double? = nil, edgeMarginMm: Double? = nil, estimate: FitsEstimate? = nil, long: Bool = false,
         whyLong: String = "", suggest: Int? = nil, reason: String? = nil) {
        self.printerId = printerId; self.name = name; self.fits = fits; self.layout = layout; self.bed = bed
        self.keptClear = keptClear; self.gapMm = gapMm; self.edgeMarginMm = edgeMarginMm; self.estimate = estimate
        self.long = long; self.whyLong = whyLong; self.suggest = suggest; self.reason = reason
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        printerId = try c.decode(String.self, forKey: .printerId)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? printerId
        fits = try c.decodeIfPresent(Int.self, forKey: .fits) ?? 0
        layout = try c.decodeIfPresent([FitsPlacement].self, forKey: .layout) ?? []
        bed = try c.decodeIfPresent(FitsBed.self, forKey: .bed)
        keptClear = try c.decodeIfPresent([String].self, forKey: .keptClear) ?? []
        gapMm = try c.decodeIfPresent(Double.self, forKey: .gapMm)
        edgeMarginMm = try c.decodeIfPresent(Double.self, forKey: .edgeMarginMm)
        estimate = try c.decodeIfPresent(FitsEstimate.self, forKey: .estimate)
        long = try c.decodeIfPresent(Bool.self, forKey: .long) ?? false
        whyLong = try c.decodeIfPresent(String.self, forKey: .whyLong) ?? ""
        suggest = try c.decodeIfPresent(Int.self, forKey: .suggest)
        reason = try c.decodeIfPresent(String.self, forKey: .reason)
    }
    private enum CodingKeys: String, CodingKey {
        case printerId, name, fits, layout, bed, keptClear, gapMm, edgeMarginMm, estimate, long, whyLong, suggest, reason
    }
}

struct FitsAnswer: Decodable, Equatable {
    var headline: String
    var printers: [FitsPrinter]
    var objectsPerCopy: Int?
    var setSizeMm: [Double]?
    var scale: Double?
    /// "evidence" or "prepare".
    var estimatesFrom: String?
    var estimateNote: String?

    init(headline: String, printers: [FitsPrinter], objectsPerCopy: Int? = nil, setSizeMm: [Double]? = nil, scale: Double? = nil,
         estimatesFrom: String? = nil, estimateNote: String? = nil) {
        self.headline = headline; self.printers = printers; self.objectsPerCopy = objectsPerCopy; self.setSizeMm = setSizeMm
        self.scale = scale; self.estimatesFrom = estimatesFrom; self.estimateNote = estimateNote
    }
}

/// A layout and plate as `POST /v1/adapt/copies` now returns them too (both optional: an older hub sends neither).
extension CopiesResult {
    var hasDrawing: Bool { bed != nil && !(layout ?? []).isEmpty }
}

extension HTTPHubClient {
    /// Shared by the direct and the relay client. Same mapping as copies: a 404 with no reason is an OLDER HUB and stays
    /// `HubError.notFound`; any refusal with words is a `CopiesFailure` carrying the hub's own sentence.
    static func fitsResult(status: Int, data: Data) throws -> Data { try copiesResult(status: status, data: data) }
}

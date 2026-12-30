import Foundation

/// THE LAYER PREVIEW'S WIRE SHAPES. `POST /v1/preview/toolpaths` (hub/printerpilot_hub/slicer/toolpaths.py,
/// docs/HUB-API-CONTRACT.md "Layer preview"). Decoded with `HubCoding` (snake case in, camel case here).
///
/// Two replies from one route. WITHOUT `from` it is the SUMMARY (`ToolpathSummary`: every layer's Z, the legend, the
/// bed). WITH `from` it is a WINDOW of layers' geometry (`ToolpathWindow`) sized to cross the relay's 1 MiB frame, and
/// `next` says where to continue. A whole print never travels as one reply.

/// Body of `POST /v1/preview/toolpaths`: a finished slicer job, or a G-code file on the hub, and optionally a window.
struct ToolpathRequest: Encodable, Equatable {
    var job: String?
    var path: String?
    var from: Int?
    var count: Int?
    var travel: Bool?
    /// Asks a window for each run's speed, fan, temperature and flow (`styles`). An older hub ignores it.
    var scalars: Bool?
    /// `false` asks the hub to read a big file in the background and answer `202 {parsing, progress}` until it is ready.
    /// A hub without that ignores it and answers as before (it blocks until the file is read).
    var wait: Bool?
    /// `true` says this app can put a layer back together from PARTS: a layer too big for one reply is then sent whole in
    /// several (`part`, `parts`) instead of being thinned until its curves are straight chords (hub). A hub that predates
    /// it ignores both fields and thins as before.
    var parts: Bool?
    /// Which part of layer `from` to send (0-based), after a reply that said `next_part`.
    var part: Int?
}

/// The hub's `202 {parsing: true, progress, reason, fix}`: it is still reading the file in the background. Not a failure:
/// the caller asks again shortly (`ToolpathPoll`). Thrown by both clients' toolpath calls, so the protocol is unchanged.
struct ToolpathParsing: Error, Equatable, Decodable {
    var parsing: Bool?
    /// 0...1, nil when the hub did not say.
    var progress: Double?
    var reason: String?
    var fix: String?

    /// Status 202 is this; anything else is not.
    static func from(status: Int, data: Data) -> ToolpathParsing? {
        guard status == 202 else { return nil }
        return (try? HubCoding.makeDecoder().decode(ToolpathParsing.self, from: data)) ?? ToolpathParsing()
    }
}

/// Asking again while the hub reads a big file. Polls every `interval` until a real answer (or a real error) comes, and
/// gives up only when the hub's progress has not moved for `stallLimit` polls in a row (15 minutes at the default
/// interval: the hub is reading, and a slow Mac reading a 2 GB file is not a fault). Cancellation stops it at once.
enum ToolpathPoll {
    static let interval: UInt64 = 750_000_000
    static let stallLimit = 1200

    struct Stalled: Error, Equatable { let progress: Double? }

    @MainActor
    static func run<T>(interval: UInt64 = interval, stallLimit: Int = stallLimit,
                       sleep: (UInt64) async throws -> Void = { try await Task.sleep(nanoseconds: $0) },
                       onProgress: (ToolpathParsing) -> Void,
                       _ op: () async throws -> T) async throws -> T {
        var last: Double?? = .none
        var still = 0
        while true {
            try Task.checkCancellation()
            do {
                return try await op()
            } catch let p as ToolpathParsing {
                onProgress(p)
                if case .some(let prev) = last, prev == p.progress { still += 1 } else { still = 0 }
                last = .some(p.progress)
                if still >= stallLimit { throw Stalled(progress: p.progress) }
                try await sleep(interval)
            }
        }
    }
}

struct ToolpathSummary: Decodable, Equatable {
    struct Source: Decodable, Equatable {
        let kind: String
        let job: String?
        let name: String?
    }
    /// One row of the legend. `name` is the slicer's own word for the feature, as written in the G-code; nil is a move
    /// that came before any `;TYPE:` comment, which is UNKNOWN and is drawn as unknown.
    struct TypeRow: Decodable, Equatable {
        let name: String?
        let lengthMm: Double
        let share: Double
        let moves: Int
    }
    struct Tool: Decodable, Equatable {
        let index: Int?
        let colour: String?
        /// Millimetres of FILAMENT this tool uses. An older hub sent the nozzle's path length here instead, about 30
        /// times bigger, so the legend no longer shows it.
        let lengthMm: Double
        /// Its weight in grams: the slicer's own figure, or worked out from the G-code when `gramsEstimated`. Absent on
        /// an older hub.
        var grams: Double? = nil
        var gramsEstimated: Bool? = nil
    }

    let source: Source?
    let layerCount: Int
    /// `[z, height]` for each layer, 0-based here. Either number is nil when the G-code did not say.
    let layers: [[Double?]]
    /// Millimetres per step of the 16-bit points, and the bed-coordinate position of step (0, 0).
    let unit: Double
    let origin: [Double]
    /// `[min x, min y, max x, max y]` of the bed the file itself declares (`printable_area`), or nil.
    let bed: [Double]?
    /// The same for the printed shape (extruding moves only).
    let bounds: [Double]?
    let types: [TypeRow]
    let tools: [Tool]
    let filamentColours: [String]
    let complete: Bool
    /// Set when the hub thinned a very large print: how many printing moves the file really has.
    let simplifiedFrom: Int?
    let moves: Int?
    /// Whether the file has any non-printing moves to show. The hub says so (`has_travel`); with no answer, none is offered.
    var hasTravel: Bool? = nil
    /// `["scalars"]` from a hub that can send speed, fan, temperature, flow and layer time. Absent on older hubs.
    var features: [String]? = nil
    /// Each scalar's lowest and highest value over the printing runs, so every client colours by the same scale. A key is
    /// absent when no run carries it, and then that colour scheme is not offered.
    var ranges: Ranges? = nil
    /// The whole print's estimated time in seconds, and where it came from (`orca_scaled` or `feedrate`), or nil.
    var estimatedTimeS: Double? = nil
    var timeSource: String? = nil
    /// The G-code file's size in bytes, and the byte offset where each layer starts (0-based here, like `layers`). With the
    /// printer's own `file_position` and `file_size` these say which layer is printing and how far into it. Use them only
    /// when the printer's `file_size` equals `fileBytes`: otherwise it is not the same file, byte for byte.
    var fileBytes: Int? = nil
    var layerOffsets: [Int]? = nil
    /// All the filament the print uses, in grams, and whether any of it is worked out rather than the slicer's.
    var gramsTotal: Double? = nil
    var gramsEstimated: Bool? = nil

    /// Decoded as named fields rather than a dictionary: snake-case conversion and dictionary keys do not mix reliably.
    struct Ranges: Decodable, Equatable {
        var speed: [Double]? = nil
        var fan: [Double]? = nil
        var temp: [Double]? = nil
        var flow: [Double]? = nil
        var width: [Double]? = nil
        var height: [Double]? = nil
        var layerTime: [Double]? = nil
    }

    func z(ofLayer index: Int) -> Double? { index >= 0 && index < layers.count ? layers[index].first ?? nil : nil }
    func height(ofLayer index: Int) -> Double? { index >= 0 && index < layers.count && layers[index].count > 1 ? layers[index][1] : nil }
    /// The layer's estimated time in seconds (the third field, from a hub with `scalars`), or nil.
    func time(ofLayer index: Int) -> Double? { index >= 0 && index < layers.count && layers[index].count > 2 ? layers[index][2] : nil }
    /// How many times the filament was pulled back in the layer (the fourth field), or nil.
    func retractions(ofLayer index: Int) -> Int? {
        index >= 0 && index < layers.count && layers[index].count > 3 ? layers[index][3].map { Int($0) } : nil
    }
    /// Whether this hub can send per-run speed, fan, temperature and flow.
    var hasScalars: Bool { features?.contains("scalars") == true }
}

struct ToolpathWindow: Decodable, Equatable {
    struct Run: Decodable, Equatable {
        /// Index into `ToolpathSummary.types`; -1 is travel, -2 a wipe.
        let type: Int
        /// -1 when the G-code named no tool.
        let tool: Int
        let width: Double?
        let count: Int
        /// Index into the layer's `styles`, present only when the window was asked for `scalars`.
        let style: Int?
        /// The byte offset where the run starts, counted from its layer's `layer_offsets` entry (the sixth field, from a hub
        /// asked for `scalars`). The printer's `file_position` picks the run printing now.
        let offset: Int?

        init(type: Int, tool: Int, width: Double?, count: Int, style: Int? = nil, offset: Int? = nil) {
            self.type = type; self.tool = tool; self.width = width; self.count = count; self.style = style; self.offset = offset
        }

        /// On the wire a run is `[type, tool, width | null, point count]`, `[..., style]` when `scalars` was asked, and
        /// `[..., style, byte offset]` from a hub that records where each run starts. Anything after that is ignored.
        init(from decoder: Decoder) throws {
            var c = try decoder.unkeyedContainer()
            type = try c.decode(Int.self)
            tool = try c.decode(Int.self)
            width = try c.decodeIfPresent(Double.self)
            count = try c.decode(Int.self)
            style = c.isAtEnd ? nil : try c.decodeIfPresent(Int.self)
            offset = c.isAtEnd ? nil : try c.decodeIfPresent(Int.self)
        }
    }
    struct Layer: Decodable, Equatable {
        /// 1-based, as a slicer's slider counts.
        let n: Int
        let runs: [Run]
        /// base64 of little-endian uint16 x, y pairs, every run's points one after the other.
        let points: String
        let simplified: Bool?
        /// `[[speed mm/s, fan %, temp C, flow mm3/s]]`, each nullable; the runs' fifth field indexes it. Only with `scalars`.
        var styles: [[Double?]]? = nil
        /// base64 of little-endian uint16 x, y pairs (the same frame as `points`): where each retraction in the layer
        /// happened, for markers. Absent when the layer has none, and from an older hub.
        var retracts: String? = nil
        /// A layer too big for one reply arrives in parts (0-based `part` of `parts`), each a complete layer of its own runs;
        /// the app puts them together. Absent for a layer that came whole.
        var part: Int? = nil
        var parts: Int? = nil
    }

    let from: Int
    let layers: [Layer]
    let next: Int?
    /// When `next` is the SAME layer: which part of it to ask for next. Absent when `next` is a new layer.
    var nextPart: Int? = nil
}

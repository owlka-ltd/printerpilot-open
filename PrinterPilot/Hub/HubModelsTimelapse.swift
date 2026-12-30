import Foundation

/// A PAST PRINT'S TIMELAPSE, as the hub reports it (`GET /v1/prints/{id}/timelapse`, hub/printerpilot_hub/timelapse.py).
///
/// The hub uses the printer's own video when it made one, else makes one from its own camera pictures. Every word the customer sees
/// (`message`, `note`, `howToEnable`) is the hub's, shown as it is; this type decides nothing in English.
///
/// Decoding is forgiving: an unknown `state` from a newer hub is kept as sent and shown as "not ready", never a failure.
struct PrintTimelapse: Codable, Hashable {
    enum State: String, Codable { case ready, building, none, failed, unknown }

    var printId: String
    var state: State
    /// `printer` (the printer's own video) or `hub` (made from the hub's camera pictures). Nil unless ready.
    var source: String?
    /// Where the video is served (direct connection only). Nil unless ready.
    var videoUrl: String?
    var bytes: Int?
    var seconds: Double?
    var frames: Int?
    var message: String?
    var note: String?
    /// Only when there is none: how the customer turns this printer's own timelapse on. The hub never does it.
    var howToEnable: String?
    /// Size of the relay-sized version the phone can fetch when away from home; nil when only the direct connection can carry it.
    var relayBytes: Int?

    init(printId: String, state: State, source: String? = nil, videoUrl: String? = nil, bytes: Int? = nil,
         seconds: Double? = nil, frames: Int? = nil, message: String? = nil, note: String? = nil, howToEnable: String? = nil,
         relayBytes: Int? = nil) {
        self.relayBytes = relayBytes
        self.printId = printId; self.state = state; self.source = source; self.videoUrl = videoUrl; self.bytes = bytes
        self.seconds = seconds; self.frames = frames; self.message = message; self.note = note; self.howToEnable = howToEnable
    }

    enum CodingKeys: String, CodingKey { case printId, state, source, videoUrl, bytes, seconds, frames, message, note, howToEnable, relayBytes }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        printId = (try? c.decode(String.self, forKey: .printId)) ?? ""
        state = ((try? c.decode(String.self, forKey: .state)).flatMap(State.init(rawValue:))) ?? .unknown
        source = try? c.decodeIfPresent(String.self, forKey: .source)
        videoUrl = try? c.decodeIfPresent(String.self, forKey: .videoUrl)
        bytes = try? c.decodeIfPresent(Int.self, forKey: .bytes)
        seconds = try? c.decodeIfPresent(Double.self, forKey: .seconds)
        frames = try? c.decodeIfPresent(Int.self, forKey: .frames)
        message = try? c.decodeIfPresent(String.self, forKey: .message)
        note = try? c.decodeIfPresent(String.self, forKey: .note)
        howToEnable = try? c.decodeIfPresent(String.self, forKey: .howToEnable)
        relayBytes = try? c.decodeIfPresent(Int.self, forKey: .relayBytes)
    }
}

/// One piece of the relay-sized video (`GET /v1/prints/{id}/timelapse/part`), as the hub sends it: JSON, because the relay carries
/// nothing else.
struct TimelapsePart: Decodable {
    var offset: Int
    var total: Int
    var dataB64: String
}

/// Away from home the video comes over the relay in pieces that each fit one relay frame (the hub's `RELAY_CHUNK_BYTES`).
enum TimelapseRelay {
    static let chunk = 384 * 1024
    /// More than this is not worth fetching one piece at a time; the hub does not offer such a file over the relay anyway.
    static let ceiling = 40 * 1024 * 1024

    /// Fetches every piece with `part(offset)` and writes them to `dest`. Pure apart from the file; the transport is passed in so a
    /// test drives it without a relay. A piece that does not advance, or a file that grows past `ceiling`, stops with words.
    static func assemble(dest: URL, part: (Int) async throws -> TimelapsePart) async throws {
        try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
        let tmp = dest.appendingPathExtension("part")
        FileManager.default.createFile(atPath: tmp.path, contents: nil)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let out = try FileHandle(forWritingTo: tmp)
        defer { try? out.close() }
        var offset = 0
        while true {
            try Task.checkCancellation()
            let p = try await part(offset)
            guard p.total <= ceiling, let bytes = Data(base64Encoded: p.dataB64), !bytes.isEmpty, p.offset == offset else {
                throw HubError.decoding("The timelapse came back in a form the app did not expect.")
            }
            try out.write(contentsOf: bytes)
            offset += bytes.count
            if offset >= p.total { break }
        }
        try out.close()
        try? FileManager.default.removeItem(at: dest)
        try FileManager.default.moveItem(at: tmp, to: dest)
    }
}

/// WHAT A PAST PRINT WAS MADE WITH (`GET /v1/prints/{id}/facts`): read by the hub from the G-code it kept, so these are the
/// slicer's settings and not a log of what the printer measured. Absent fields are not drawn; nothing is defaulted.
struct PrintFacts: Codable, Hashable {
    struct Filament: Codable, Hashable {
        var slot: Int
        var grams: Double
        var colour: String?
        var type: String?
    }
    var available: Bool
    var why: String?
    var filaments: [Filament]
    var totalGrams: Double?
    var layerHeightMm: Double?
    var firstLayerHeightMm: Double?
    var layers: Int?
    var nozzleC: Double?
    var nozzleFirstLayerC: Double?
    var bedC: Double?
    var bedFirstLayerC: Double?
    var bedPlate: String?

    init(available: Bool, why: String? = nil, filaments: [Filament] = [], totalGrams: Double? = nil, layerHeightMm: Double? = nil,
         firstLayerHeightMm: Double? = nil, layers: Int? = nil, nozzleC: Double? = nil, nozzleFirstLayerC: Double? = nil,
         bedC: Double? = nil, bedFirstLayerC: Double? = nil, bedPlate: String? = nil) {
        self.available = available; self.why = why; self.filaments = filaments; self.totalGrams = totalGrams
        self.layerHeightMm = layerHeightMm; self.firstLayerHeightMm = firstLayerHeightMm; self.layers = layers
        self.nozzleC = nozzleC; self.nozzleFirstLayerC = nozzleFirstLayerC; self.bedC = bedC
        self.bedFirstLayerC = bedFirstLayerC; self.bedPlate = bedPlate
    }

    enum CodingKeys: String, CodingKey {
        case available, why, filaments, totalGrams, layerHeightMm, firstLayerHeightMm, layers, nozzleC, nozzleFirstLayerC
        case bedC, bedFirstLayerC, bedPlate
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        available = (try? c.decode(Bool.self, forKey: .available)) ?? false
        why = try? c.decodeIfPresent(String.self, forKey: .why)
        filaments = (try? c.decodeIfPresent([Filament].self, forKey: .filaments)) ?? []
        totalGrams = try? c.decodeIfPresent(Double.self, forKey: .totalGrams)
        layerHeightMm = try? c.decodeIfPresent(Double.self, forKey: .layerHeightMm)
        firstLayerHeightMm = try? c.decodeIfPresent(Double.self, forKey: .firstLayerHeightMm)
        layers = try? c.decodeIfPresent(Int.self, forKey: .layers)
        nozzleC = try? c.decodeIfPresent(Double.self, forKey: .nozzleC)
        nozzleFirstLayerC = try? c.decodeIfPresent(Double.self, forKey: .nozzleFirstLayerC)
        bedC = try? c.decodeIfPresent(Double.self, forKey: .bedC)
        bedFirstLayerC = try? c.decodeIfPresent(Double.self, forKey: .bedFirstLayerC)
        bedPlate = try? c.decodeIfPresent(String.self, forKey: .bedPlate)
    }
}

/// The pure part of the two new cards: what each answer says on screen. Kept out of the views so a test pins the words.
enum PrintTimelapseLogic {
    /// What the timelapse card shows.
    enum Shown: Equatable {
        /// Asking, or the hub is getting it ready.
        case working(String)
        /// Ready on the hub; the app now fetches the video (direct connection only).
        case fetch(note: String?, seconds: Double?, bytes: Int?)
        /// There is none: why, and how to turn it on (when the hub knows).
        case none(why: String, howTo: String?)
        case failed(String)
    }

    static func shown(_ t: PrintTimelapse?, hubReached: Bool) -> Shown {
        guard let t else {
            return hubReached ? .working("Checking for a timelapse.")
                              : .none(why: "The hub could not be reached, so the timelapse could not be checked.", howTo: nil)
        }
        switch t.state {
        case .ready:
            return .fetch(note: t.note, seconds: t.seconds, bytes: t.bytes)
        case .building:
            return .working(t.message ?? "Getting the timelapse ready.")
        case .none:
            return .none(why: t.message ?? "There is no timelapse for this print.", howTo: t.howToEnable)
        case .failed:
            return .failed(t.message ?? "The timelapse could not be made.")
        case .unknown:
            return .none(why: t.message ?? "The hub has no timelapse for this print.", howTo: nil)
        }
    }

    /// True while the app should ask again (the hub is still working).
    static func shouldPoll(_ t: PrintTimelapse?) -> Bool { t == nil || t?.state == .building }

    static func lengthText(seconds: Double?, bytes: Int?) -> String? {
        var parts: [String] = []
        if let s = seconds, s >= 1 { parts.append(s >= 60 ? String(format: "%d min %02d s", Int(s) / 60, Int(s) % 60) : "\(Int(s)) s") }
        if let b = bytes, b > 0 { parts.append(ByteCountFormatter.string(fromByteCount: Int64(b), countStyle: .file)) }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// The made-with lines. Grams are to one decimal, the way the slicer states them; a field the hub did not send is not drawn.
    static func factLines(_ f: PrintFacts) -> [(label: String, value: String)] {
        var out: [(String, String)] = []
        if let h = f.layerHeightMm {
            var v = String(format: "%.2g mm", h)
            if let first = f.firstLayerHeightMm, abs(first - h) > 0.001 { v += String(format: ", first layer %.2g mm", first) }
            out.append(("Layer height", v))
        }
        if let n = f.nozzleC {
            var v = "\(Int(n.rounded())) °C"
            if let first = f.nozzleFirstLayerC, abs(first - n) > 0.5 { v += ", first layer \(Int(first.rounded())) °C" }
            out.append(("Nozzle", v))
        }
        if let b = f.bedC {
            var v = "\(Int(b.rounded())) °C"
            if let first = f.bedFirstLayerC, abs(first - b) > 0.5 { v += ", first layer \(Int(first.rounded())) °C" }
            if let p = f.bedPlate, !p.isEmpty { v += " (\(p))" }
            out.append(("Bed", v))
        }
        if let l = f.layers { out.append(("Layers", "\(l)")) }
        return out
    }

    static func gramsText(_ g: Double) -> String { String(format: "%.1f g", g) }
}

/// The small shared parts of the two transports' timelapse calls.
enum PrintTimelapseWire {
    static func escaped(_ id: String) -> String {
        id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed.subtracting(CharacterSet(charactersIn: "/"))) ?? id
    }

    /// Where a downloaded video is kept for the run of the app (the system clears the temporary folder on its own).
    static func localFile(printId: String, relay: Bool = false) -> URL {
        let safe = printId.map { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" ? String($0) : "_" }.joined()
        return FileManager.default.temporaryDirectory.appendingPathComponent("pp-timelapse", isDirectory: true)
            .appendingPathComponent(relay ? "\(safe).relay.mp4" : "\(safe).mp4")
    }

    static func isUsable(_ url: URL) -> Bool {
        ((try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? 0) > 0
    }

    static func keep(_ tmp: URL, as dest: URL) throws {
        try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? FileManager.default.removeItem(at: dest)
        try FileManager.default.moveItem(at: tmp, to: dest)
    }
}

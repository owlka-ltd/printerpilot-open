import Foundation

/// `GET /v1/printers/{id}/bed`. Decoded with `HubCoding` (snake case in).
///
/// `known == false` is an ANSWER, not a failure: the hub looked, the printer did not report its travel and the
/// catalogue has no published figure, so there is nothing true to draw.
struct BedSize: Decodable, Equatable {
    let known: Bool
    let width: Double?
    let depth: Double?
    /// "printer" (the printer reported its own travel), "catalogue" (OrcaSlicer's printable area for it) or "unknown".
    let source: String?
    let reason: String?

    init(known: Bool, width: Double?, depth: Double?, source: String?, reason: String? = nil) {
        self.known = known; self.width = width; self.depth = depth; self.source = source; self.reason = reason
    }
}

/// Body of `POST /v1/preview/model`: a file the hub already holds, by path, or the model behind a prepared file.
struct PreviewModelRequest: Encodable, Equatable {
    var path: String?
    var adaptJob: String?
    /// How detailed a simplified preview may be. nil = the hub's own target (150,000). The RELAY client sends
    /// `relayMaxTriangles`, because a full-size preview (~2.8 MB) does not fit the relay's 1 MiB frame and comes back 413.
    /// An older hub ignores the field.
    var maxTriangles: Int? = nil
    /// Which frame-sized piece of the packed full-detail reply to send (0-based). nil = the ordinary JSON reply. An older hub
    /// ignores it and answers with the ordinary reply, which `PackedPreview.load` reads as "no full detail here".
    var chunk: Int? = nil
    /// ONE slicer plate of a multi-plate 3MF (1, 2, ...); nil = the whole file. An older hub ignores it.
    var plate: Int? = nil
    /// The viewer's first ask, not yet knowing what the file holds: a file of several plates then answers with the one the
    /// viewer opens on, so it is shown once. An older hub ignores it and sends the whole file.
    var openPlate: Bool? = nil

    /// Passed as `plate` to mean "the plate to open on": it goes to the hub as `open_plate`, never as a plate number.
    static let openingPlate = 0

    init(path: String?, adaptJob: String?, maxTriangles: Int? = nil, chunk: Int? = nil, plate: Int? = nil) {
        self.path = path; self.adaptJob = adaptJob; self.maxTriangles = maxTriangles; self.chunk = chunk
        self.plate = plate == Self.openingPlate ? nil : plate
        self.openPlate = plate == Self.openingPlate ? true : nil
    }

    /// hub/printerpilot_hub/preview3mf.py `RELAY_TARGET_TRIANGLES`; the hub also checks the reply's bytes and simplifies
    /// further if it would still not fit.
    static let relayMaxTriangles = 30_000
    /// Asks for the hub's best. A current hub caps it at its own `FULL_DETAIL_TRIANGLES` (1,000,000, chosen by looking); an
    /// older one sends every triangle up to this many.
    static let fullDetail = 3_000_000
}

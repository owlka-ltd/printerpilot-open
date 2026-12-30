import Foundation

/// What the demo hub answers for the 3D viewer, so the demo (and App Review) can see the feature without a Mac.
///
/// The demo models are GENERATED here (boxes), not recordings of anyone's file, and the demo bed sizes are the demo
/// printers' own published sizes.
extension MockHub {
    func previewModel(path: String?, adaptJob: String?) async throws -> ModelPreview3MF {
        previewRequests.append(PreviewModelRequest(path: path, adaptJob: adaptJob))
        if previewFails { throw HubError.transport("This model could not be drawn.") }
        if let previewReply { return previewReply }
        #if DEBUG
        // UI tests can point the demo at a real reply from the hub (a JSON file) to look at a real model.
        if let p = ProcessInfo.processInfo.environment["PP_DEMO_MODEL_JSON"], let d = FileManager.default.contents(atPath: p) {
            return try HubCoding.decode(ModelPreview3MF.self, from: d)
        }
        #endif
        if MockOwnerSized.on { return MockOwnerSized.model() }
        let name = (path ?? adaptJob ?? "").lowercased()
        let one = name.contains("lighthouse") || adaptJob != nil ? DemoModel.lighthouse() : DemoModel.block()
        // The demo's copies: a path the mock handed out for a plate (`...#copies=N`), or a prepared job it was told to copy.
        let n = path.flatMap { $0.components(separatedBy: "#copies=").last.flatMap(Int.init) } ?? adaptJob.flatMap { demoCopies[$0] } ?? 1
        return n > 1 ? DemoModel.tiled(one, copies: n) : one
    }

    /// Demo capacities: how many 80 x 50 mm blocks fit each demo printer's plate with 8 mm between them.
    static let demoCopyCapacity: [String: Int] = ["u1": 9, "sv08-max": 30, "k1-max": 12, "core-one": 6, "a1": 9]

    func addCopies(_ request: CopiesRequest) async throws -> CopiesResult {
        copiesCalls.append(request)
        if copiesUnavailable { throw HubError.notFound }
        let full = Self.demoCopyCapacity[request.printer ?? "u1"] ?? 9
        let cap = request.scale.map { $0 < 1 ? Int(Double(full) / ($0 * $0)) : full } ?? full      // more fit when smaller
        if let c = request.count, c > cap {
            throw CopiesFailure(status: 422,
                                reason: "Only \(cap) of the \(c) copies fit on the plate: one copy is 80 x 50 mm, with 8 mm between them.",
                                fix: "Ask for \(cap) or fewer, or use fill the plate.", maxFit: cap)
        }
        let n = request.fill == true ? cap : (request.count ?? 1)
        let headline = request.fill == true ? "Filled the plate: \(n) copies fit. Each is 80 x 50 mm with 8 mm between them."
                                            : "\(n) \(n == 1 ? "copy" : "copies") on the plate. Each is 80 x 50 mm with 8 mm between them."
        if let job = request.adaptJob {
            demoCopies[job] = n
            return CopiesResult(placed: n, maxFit: cap, path: nil, headline: headline, filled: request.fill, reset: n == 1 ? true : nil)
        }
        return CopiesResult(placed: n, maxFit: cap, path: "\(request.path ?? "/lib/model.3mf")#copies=\(n)", headline: headline,
                            filled: request.fill)
    }

    func bedSize(printerId: String) async throws -> BedSize {
        switch printerId {
        case "sv08-max": return BedSize(known: true, width: 500, depth: 500, source: "printer")
        case "u1": return BedSize(known: true, width: 270, depth: 270, source: "catalogue")
        case "k1-max": return BedSize(known: true, width: 300, depth: 300, source: "catalogue")
        case "core-one": return BedSize(known: true, width: 250, depth: 220, source: "catalogue")
        case "a1": return BedSize(known: true, width: 256, depth: 256, source: "catalogue")
        default: return BedSize(known: false, width: nil, depth: nil, source: "unknown", reason: PlateSizing.unknownSentence)
        }
    }
}

enum DemoModel {
    /// An axis-aligned box as the hub's wire format: 8 shared corners, 12 triangles.
    static func box(_ x0: Float, _ y0: Float, _ z0: Float, _ x1: Float, _ y1: Float, _ z1: Float, colour: String?) -> ModelPreview3MF.Part {
        let v: [Float] = [x0, y0, z0, x1, y0, z0, x1, y1, z0, x0, y1, z0, x0, y0, z1, x1, y0, z1, x1, y1, z1, x0, y1, z1]
        let i: [UInt32] = [0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7]
        return ModelPreview3MF.Part(colour: colour, vertexCount: 8, triangleCount: 12,
                                    vertices: v.withUnsafeBufferPointer { Data(buffer: $0) },
                                    indices: i.withUnsafeBufferPointer { Data(buffer: $0) })
    }

    private static func model(_ parts: [ModelPreview3MF.Part], lo: [Double], hi: [Double], coloured: Bool) -> ModelPreview3MF {
        ModelPreview3MF(coloured: coloured, colours: parts.compactMap(\.colour).sorted(), triangleCount: parts.count * 12, parts: parts,
                        bounds: .init(min: lo, max: hi))
    }

    /// A stepped tower in two colours, 70 x 70 x 180 mm, placed away from the origin like a slicer's own coordinates.
    static func lighthouse() -> ModelPreview3MF {
        let parts = [box(100, 100, 0, 170, 170, 20, colour: "#FFFFFF"),
                     box(112, 112, 20, 158, 158, 110, colour: "#E04848"),
                     box(120, 120, 110, 150, 150, 160, colour: "#FFFFFF"),
                     box(112, 112, 160, 158, 158, 180, colour: "#E04848")]
        return model(parts, lo: [100, 100, 0], hi: [170, 170, 180], coloured: true)
    }

    /// ``copies`` of a demo model on a grid, 8 mm apart: what the demo shows after "copies" (the real hub lays out the real file).
    static func tiled(_ m: ModelPreview3MF, copies n: Int) -> ModelPreview3MF {
        let lo = m.bounds?.min ?? [0, 0, 0], hi = m.bounds?.max ?? [80, 50, 30]
        let w = hi[0] - lo[0] + 8, d = hi[1] - lo[1] + 8
        let cols = max(1, Int(Double(n).squareRoot().rounded(.up)))
        var parts: [ModelPreview3MF.Part] = []
        for k in 0..<n {
            let dx = Float(Double(k % cols) * w), dy = Float(Double(k / cols) * d)
            for p in m.parts {
                let raw = p.vertices
                var v = raw.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
                for i in stride(from: 0, to: v.count, by: 3) { v[i] += dx; v[i + 1] += dy }
                parts.append(ModelPreview3MF.Part(colour: p.colour, vertexCount: p.vertexCount, triangleCount: p.triangleCount,
                                                  vertices: v.withUnsafeBufferPointer { Data(buffer: $0) },
                                                  indices: p.indices))
            }
        }
        let rows = (n + cols - 1) / cols
        return ModelPreview3MF(coloured: m.coloured, colours: m.colours, triangleCount: m.triangleCount * n, parts: parts,
                               bounds: .init(min: lo, max: [hi[0] + Double(cols - 1) * w, hi[1] + Double(rows - 1) * d, hi[2]]))
    }

    /// One plain block, 80 x 50 x 30 mm.
    static func block() -> ModelPreview3MF {
        model([box(0, 0, 0, 80, 50, 30, colour: nil)], lo: [0, 0, 0], hi: [80, 50, 30], coloured: false)
    }
}

// MARK: - How many fit (demo and tests)

extension MockHub {
    /// Demo plates (width x depth, mm) and the strip along the back each one keeps clear, in the demo printers' own published sizes.
    private static let demoFitsPrinters: [(id: String, name: String, w: Double, d: Double, strip: String)] = [
        ("sv08-max", "SV08 Max", 500, 500, "Purge line"),
        ("u1", "Snapmaker U1", 270, 270, "Wipe area"),
        ("a1", "Bambu A1", 256, 256, "Nozzle wipe"),
    ]

    /// A model's footprint for the demo: a path naming a macaroon is 75 x 75 mm; anything else is the 80 x 50 mm block.
    private static func demoFootprint(_ name: String) -> (w: Double, d: Double) {
        name.lowercased().contains("macaroon") ? (75, 75) : (80, 50)
    }

    /// Demo size table: the same grid arithmetic as the demo's `copiesFit`, at each size. Per-piece figures grow as size^2.5 (grams)
    /// and size^1.9 (time) from 81 g / 5.8 h at 100%, the shape the real slicer showed for a real model.
    func sizeTable(_ request: SizeTableRequest) async throws -> SizeTableAnswer {
        sizeTableCalls.append(request)
        if copiesUnavailable { throw HubError.notFound }
        if sizeTableDrops > 0 { sizeTableDrops -= 1; throw HubError.transport("The connection to your Mac was closed.") }
        guard let p = Self.demoFitsPrinters.first(where: { $0.id == request.printer }) else {
            throw CopiesFailure(status: 404, reason: "No such printer.", fix: "")
        }
        let (fw, fd) = Self.demoFootprint(request.path)
        let margin = 8.0, gap = 6.0
        let scales = request.scales ?? SizeTableLogic.steps(current: request.scale ?? 1)
        let rows = scales.map { s -> SizeTableRow in
            let cols = max(0, Int((p.w - 2 * margin + gap) / (fw * s + gap)))
            let lines = max(0, Int((p.d - 2 * margin + gap) / (fd * s + gap)))
            return SizeTableRow(scale: s, fits: cols * lines, largestMm: (max(fw, fd) * s * 10).rounded() / 10,
                                heightMm: 30 * s, footprintMm: [fw * s, fd * s])
        }
        let cur = request.scale ?? 1
        return SizeTableAnswer(printerId: p.id, name: p.name, rows: rows, gapMm: gap, scale: cur,
                               insight: SizeTableLogic.insight(rows: rows, current: cur))
    }

    func sizeEstimate(_ request: SizeEstimateRequest) async throws -> SizeEstimateAnswer {
        sizeEstimateCalls.append(request)
        if copiesUnavailable { throw HubError.notFound }
        let asked = sizeEstimateCalls.count
        if asked <= sizeEstimateWaits { return SizeEstimateAnswer(state: "running", rows: []) }
        if sizeEstimateFails {
            return SizeEstimateAnswer(state: "failed", message: "The slicer could not slice this one piece at this size.", rows: [])
        }
        let rows = request.scales.map { s in
            SizeEstimateRow(scale: s, grams: (81 * pow(s, 2.5) * 10).rounded() / 10, seconds: (20800 * pow(s, 1.9)).rounded(),
                            basis: "slicer", calibrated: abs(s - 0.6) < 0.1, from: "the slicer's own estimate for one piece")
        }
        return SizeEstimateAnswer(state: "done", rows: rows,
                                  accuracy: "These come from the slicer's standard settings for this printer, not yours, so expect them to be within about 25%.",
                                  sliceCount: 2, historyCount: 0)
    }

    func copiesFit(_ request: FitsRequest) async throws -> FitsAnswer {
        fitsCalls.append(request)
        if copiesUnavailable { throw HubError.notFound }
        let (fw, fd) = Self.demoFootprint(request.path ?? "macaroon")
        let margin = 8.0, gap = 6.0
        var wanted = request.printers
        if request.adaptJob != nil { wanted = ["u1"] }
        let rows: [FitsPrinter] = Self.demoFitsPrinters.filter { wanted == nil || wanted!.contains($0.id) }.map { p in
            let cols = max(0, Int((p.w - 2 * margin + gap) / (fw + gap)))
            let lines = max(0, Int((p.d - 2 * margin + gap) / (fd + gap)))
            var layout: [FitsPlacement] = []
            let x0 = (p.w - (Double(cols) * (fw + gap) - gap)) / 2
            let y0 = margin
            for r in 0..<lines {
                for c in 0..<cols {
                    let x = x0 + Double(c) * (fw + gap), y = y0 + Double(r) * (fd + gap)
                    layout.append(FitsPlacement(angle: 0, x: x + fw / 2, y: y + fd / 2,
                                                polygon: [[x, y], [x + fw, y], [x + fw, y + fd], [x, y + fd]]))
                }
            }
            // The demo's `addCopies` has its own capacities, so for the block the two agree (Prepare N never exceeds what fits).
            // The macaroon is the one model whose numbers are exactly the spec's (36 / 9 / 9), so it is left as drawn.
            if !(request.path ?? "macaroon").lowercased().contains("macaroon"), let cap = Self.demoCopyCapacity[p.id] { layout = Array(layout.prefix(cap)) }
            let strip = FitsKeepOut(what: p.strip, polygon: [[0, p.d - margin], [p.w, p.d - margin], [p.w, p.d], [0, p.d]])
            let bed = FitsBed(polygon: [[0, 0], [p.w, 0], [p.w, p.d], [0, p.d]], sizeMm: [p.w, p.d], keptClear: [strip])
            var row = FitsPrinter(printerId: p.id, name: p.name, fits: layout.count, layout: layout, bed: bed, keptClear: [p.strip],
                                  gapMm: gap, edgeMarginMm: margin)
            if layout.isEmpty { row.reason = "Not even one fits: one copy is \(Int(fw)) x \(Int(fd)) mm with \(Int(gap)) mm around it, and the \(p.name)'s bed is \(Int(p.w)) x \(Int(p.d)) mm." }
            // Evidence is a kept 9-copy print on the U1 (the only printer with a time); the A1 borrows its weight.
            let basis = "your 9-copy print of this model on the Snapmaker U1"
            if p.id == "u1" && !layout.isEmpty {
                let n = Double(layout.count)
                row.estimate = FitsEstimate(grams: (81.1 * n * 10).rounded() / 10, seconds: (20800 * n).rounded(), basis: "From \(basis).")
                if 20800 * n > 24 * 3600 {
                    row.long = true
                    row.whyLong = "A full plate is about \(Int((20800 * n / 3600).rounded())) hours."
                    row.suggest = max(1, Int(24 * 3600 / 20800))
                }
            } else if p.id == "a1" && !layout.isEmpty {
                row.estimate = FitsEstimate(grams: (81.1 * Double(layout.count) * 10).rounded() / 10, seconds: nil,
                                            basis: "Weight from \(basis); the time comes with Prepare.")
            }
            return row
        }
        let parts = rows.filter { $0.bed != nil }.map { "\($0.fits) on the \($0.name)" }
        return FitsAnswer(headline: parts.isEmpty ? "I do not know the size of any printer's bed, so I cannot say how many fit."
                                                  : "Fits " + parts.joined(separator: " \u{00B7} "),
                          printers: rows, objectsPerCopy: 1, setSizeMm: [fw, fd], scale: request.scale ?? 1,
                          estimatesFrom: "evidence", estimateNote: nil)
    }
}

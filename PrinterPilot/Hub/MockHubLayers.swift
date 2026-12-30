import Foundation

/// What the demo hub answers for the layer preview, so the demo (and App Review) can open "See the layers" without a Mac.
///
/// KNOWN FACSIMILE: the demo hub draws this one generated vase under WHATEVER model was sliced (the demo has no slicer, so
/// there is no real toolpath for any model). That is fine for showing the feature without a Mac, and it is why the summary's
/// source name says "Demo vase (generated)". A real hub always sends the toolpaths of the slice the screen is about.
///
/// The demo print is GENERATED here (a short round vase: two walls, a floor, a roof and a zig-zag of infill between), written
/// in the REAL wire format (16-bit points, the hub's windows of layers, `next`), so the same decoder and the same windowing
/// run as against a real hub. It is not a recording of anyone's slice.
///
/// It also carries what a hub sends (`features: ["scalars"]`, `ranges`, each layer's time, and each run's speed, fan,
/// temperature and flow), made up by rule here and SAID to be: the walls slower than the infill, the fan off for the first
/// three layers, the first layer hotter. So the number colour schemes have something to show in the demo.
///
/// With `PP_DEMO_TOOLPATHS_DIR` set (DEBUG only) the demo answers with the files in that folder instead: `summary.json` and
/// `window-<from>.json`, which are verbatim replies of the REAL route for a real sliced file. That is how a screenshot shows
/// a real slice without pairing a hub into the simulator.
extension MockHub {
    func toolpathSummary(job: String?, path: String?) async throws -> ToolpathSummary {
        #if DEBUG
        if let dir = ProcessInfo.processInfo.environment["PP_DEMO_TOOLPATHS_DIR"],
           let d = FileManager.default.contents(atPath: dir + "/summary.json") {
            return try HubCoding.decode(ToolpathSummary.self, from: d)
        }
        #endif
        return DemoToolpaths.summary
    }

    func toolpathLayers(job: String?, path: String?, from: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        try await toolpathLayerPart(job: job, path: path, from: from, part: 0, count: count, travel: travel)
    }

    /// The replay folder holds `window-<from>.json`, and `window-<from>-<part>.json` for a layer the hub sent in parts.
    func toolpathLayerPart(job: String?, path: String?, from: Int, part: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        #if DEBUG
        if let dir = ProcessInfo.processInfo.environment["PP_DEMO_TOOLPATHS_DIR"] {
            guard let d = FileManager.default.contents(atPath: dir + "/window-\(from)-\(part).json")
                    ?? (part == 0 ? FileManager.default.contents(atPath: dir + "/window-\(from).json") : nil) else { throw HubError.notFound }
            return try HubCoding.decode(ToolpathWindow.self, from: d)
        }
        #endif
        return DemoToolpaths.window(from: from, count: min(count, DemoToolpaths.perWindow), travel: travel)
    }
}

enum DemoToolpaths {
    /// 120 for the demo; 450 with `--mockhub-owner-sized` (DEBUG), the size of a real tower (`MockOwnerSized`).
    static let layerCount = MockOwnerSized.on ? MockOwnerSized.layerCount : 120
    static let layerHeight = 0.2
    static let perWindow = 40
    static let unit = 0.01
    static let bed = [0.0, 0.0, 270.0, 270.0]
    static let centre = (135.0, 135.0)
    /// Feature names as OrcaSlicer writes them; the index in this list is the wire's type index.
    static let names = ["Bottom surface", "Inner wall", "Outer wall", "Sparse infill", "Top surface"]

    /// Speed in mm/s by feature (the index in `names`): walls slow, infill fast, as a slicer's defaults are.
    static func speed(ofType t: Int, layer n: Int) -> Double {
        let base: [Double] = [80, 150, 60, 220, 100]
        return n == 1 ? 40 : base[t]
    }
    static func fan(layer n: Int) -> Double { n <= 3 ? 0 : 100 }
    static func temp(layer n: Int) -> Double { n == 1 ? 225 : 215 }
    static let width = 0.45
    static func flow(ofType t: Int, layer n: Int) -> Double { (speed(ofType: t, layer: n) * width * layerHeight * 10).rounded() / 10 }

    /// Length over speed for every run in the layer, in seconds.
    static func time(layer n: Int) -> Double {
        let t = runs(layer: n).reduce(0.0) { acc, run in
            var len = 0.0
            for i in 1..<run.1.count { len += hypot(run.1[i].0 - run.1[i - 1].0, run.1[i].1 - run.1[i - 1].1) }
            return acc + len / speed(ofType: run.0, layer: n)
        }
        return (t * 10).rounded() / 10
    }

    static var summary: ToolpathSummary {
        let layers: [[Double?]] = (1...layerCount).map { [Double($0) * layerHeight, layerHeight, time(layer: $0), 1] }
        let lengths = lengthsByType()
        let total = lengths.reduce(0, +)
        // Two filaments, as a two-colour print has: the walls in tool 0, everything else in tool 1.
        let toolLen = toolLengths()
        // As the hub sends it: the FILAMENT each tool pushes (a bead of width x layer height, over a 1.75 mm
        // filament's cross-section) and its weight in PLA, marked as worked out.
        let area = Double.pi * 1.75 * 1.75 / 4
        let filament = toolLen.map { $0 * width * layerHeight / area }
        let grams = filament.map { ($0 * area * 1.24 / 1000 * 100).rounded() / 100 }
        let tools: [ToolpathSummary.Tool] = [.init(index: 0, colour: "#26A69A", lengthMm: filament[0], grams: grams[0], gramsEstimated: true),
                                             .init(index: 1, colour: "#E64A19", lengthMm: filament[1], grams: grams[1], gramsEstimated: true)]
        let rows = names.enumerated().map { i, n in
            ToolpathSummary.TypeRow(name: n, lengthMm: lengths[i], share: total > 0 ? lengths[i] / total : 0, moves: 1)
        }
        let speeds = (1...layerCount).flatMap { n in runs(layer: n).map { speed(ofType: $0.0, layer: n) } }
        let flows = (1...layerCount).flatMap { n in runs(layer: n).map { flow(ofType: $0.0, layer: n) } }
        let times = (1...layerCount).map(time(layer:))
        let ranges = ToolpathSummary.Ranges(speed: [speeds.min()!, speeds.max()!], fan: [0, 100], temp: [215, 225],
                                            flow: [flows.min()!, flows.max()!], width: [width, width],
                                            height: [layerHeight, layerHeight], layerTime: [times.min()!, times.max()!])
        return ToolpathSummary(source: .init(kind: "job", job: "demo", name: "Demo vase (generated)"), layerCount: layerCount, layers: layers,
                               unit: unit, origin: [bed[0], bed[1]], bed: bed, bounds: [centre.0 - 24, centre.1 - 24, centre.0 + 24, centre.1 + 24],
                               types: rows, tools: tools, filamentColours: ["#26A69A", "#E64A19"],
                               complete: true, simplifiedFrom: nil, moves: nil, hasTravel: true,
                               features: ["scalars"], ranges: ranges, estimatedTimeS: (times.reduce(0, +) * 10).rounded() / 10,
                               timeSource: "feedrate", gramsTotal: grams.reduce(0, +), gramsEstimated: true)
    }

    /// The runs of one layer as (type index, points in bed millimetres).
    static func runs(layer n: Int) -> [(Int, [(Double, Double)])] {
        func ring(_ r: Double) -> [(Double, Double)] {
            (0...48).map { k in
                let a = 2 * Double.pi * Double(k) / 48
                return (centre.0 + r * cos(a), centre.1 + r * sin(a))
            }
        }
        // A vase that swells and narrows: the walls follow it.
        let r = 20 + 4 * sin(Double(n) / Double(layerCount) * 2 * Double.pi)
        var out: [(Int, [(Double, Double)])] = []
        let solidFloor = n <= 4, solidRoof = n > layerCount - 4
        out.append((1, ring(r - 0.5)))
        out.append((2, ring(r)))
        let inner = r - 1.2
        var y = centre.1 - inner + 1
        var flip = false
        var zig: [(Double, Double)] = []
        let step = (solidFloor || solidRoof) ? 0.5 : 5.0
        while y < centre.1 + inner - 1 {
            let dy = y - centre.1
            let half = max((inner * inner - dy * dy).squareRoot() - 0.4, 0)
            let (x0, x1) = (centre.0 - half, centre.0 + half)
            zig += flip ? [(x1, y), (x0, y)] : [(x0, y), (x1, y)]
            flip.toggle()
            y += step
        }
        if zig.count >= 2 { out.append((solidFloor ? 0 : solidRoof ? 4 : 3, zig)) }
        return out
    }

    /// The walls are printed in tool 0, the floor, roof and infill in tool 1.
    static func tool(ofType t: Int) -> Int { (t == 1 || t == 2) ? 0 : 1 }

    private static func toolLengths() -> [Double] {
        var lengths = [0.0, 0.0]
        for n in 1...layerCount {
            for (t, pts) in runs(layer: n) {
                for i in 1..<pts.count { lengths[tool(ofType: t)] += hypot(pts[i].0 - pts[i - 1].0, pts[i].1 - pts[i - 1].1) }
            }
        }
        return lengths
    }

    /// The move from where the outer wall ends to where the infill starts: one non-printing run per layer.
    static func travelRun(layer n: Int) -> [(Double, Double)] {
        let r = 20 + 4 * sin(Double(n) / Double(layerCount) * 2 * Double.pi)
        return [(centre.0 + r, centre.1), (centre.0 - 12, centre.1 - 12)]
    }

    private static func lengthsByType() -> [Double] {
        var lengths = [Double](repeating: 0, count: names.count)
        for n in 1...layerCount {
            for (t, pts) in runs(layer: n) {
                for i in 1..<pts.count { lengths[t] += hypot(pts[i].0 - pts[i - 1].0, pts[i].1 - pts[i - 1].1) }
            }
        }
        return lengths
    }

    private static func append(_ p: (Double, Double), to bytes: inout Data) {
        for v in [UInt16((p.0 - bed[0]) / unit), UInt16((p.1 - bed[1]) / unit)] {
            var le = v.littleEndian
            withUnsafeBytes(of: &le) { bytes.append(contentsOf: $0) }
        }
    }

    static func window(from: Int, count: Int, travel: Bool = false) -> ToolpathWindow {
        let last = min(from + count - 1, layerCount)
        var layers: [ToolpathWindow.Layer] = []
        for n in from...max(from, last) where n <= layerCount {
            var wire: [ToolpathWindow.Run] = []
            var bytes = Data()
            var styles: [[Double?]] = []
            for (t, pts) in runs(layer: n) {
                // As the real hub with `scalars: true`: a fifth field indexing the layer's styles table.
                let st: [Double?] = [speed(ofType: t, layer: n), fan(layer: n), temp(layer: n), flow(ofType: t, layer: n)]
                let si = styles.firstIndex(of: st) ?? { styles.append(st); return styles.count - 1 }()
                wire.append(.init(type: t, tool: tool(ofType: t), width: width, count: pts.count, style: si))
                for p in pts { append(p, to: &bytes) }
            }
            // As the real hub: the non-printing move is there only when it was asked for.
            if travel {
                let pts = travelRun(layer: n)
                wire.append(.init(type: -1, tool: -1, width: nil, count: pts.count))
                for p in pts { append(p, to: &bytes) }
            }
            layers.append(.init(n: n, runs: wire, points: bytes.base64EncodedString(), simplified: nil, styles: styles))
        }
        return ToolpathWindow(from: from, layers: layers, next: last < layerCount ? last + 1 : nil)
    }
}

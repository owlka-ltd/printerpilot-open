import Foundation
import simd

// MAINSAIL'S LIVE G-CODE VIEW, AND ORCA'S IN-LAYER SCRUBBER: the decisions, kept apart from SceneKit so each is a unit test.
//
// The hub's layer preview summary carries `file_bytes` and `layer_offsets` (the byte each layer starts at), and a window
// asked for `scalars` carries each run's byte offset inside its layer. The printer reports `file_position` (how far it has
// read) and `file_size`. Together they say which layer is printing and which move inside it, exactly as Mainsail's viewer
// works it out. That holds only when the printer's file IS the hub's copy, byte for byte (`file_size == file_bytes`);
// otherwise the printer's own layer number is all there is, and the screen says so.
//
// READ-ONLY. Nothing here sends a printer command: the printer's state is read, the G-code is read.

/// Where the printer is in the file it is printing.
struct LivePrintPosition: Equatable {
    /// 1-based, in the file's own layer numbering (the preview's).
    let layer: Int
    /// Bytes from the start of `layer` to where the printer has read. nil when the printer's file is not the hub's copy
    /// byte for byte: then only the layer is known, from the printer's own count.
    let offsetInLayer: Int?
    /// How many bytes `layer` takes in the file (to the next layer's start, or the end of the file). nil when not known.
    let layerBytes: Int?
    /// True while the printer is still on the start of the file (heating, homing, the purge line): before layer 1.
    var beforeFirstLayer = false

    /// Whether where-inside-the-layer is known.
    var exact: Bool { offsetInLayer != nil }
}

enum LiveLayers {
    /// The printer's file is the hub's copy only when the sizes agree to the byte (the contract's rule).
    static func sameFile(printerFileSize: Int?, summary s: ToolpathSummary) -> Bool {
        guard let a = printerFileSize, let b = s.fileBytes, a > 0 else { return false }
        return a == b
    }

    /// The 1-based layer whose bytes hold `position`: the last layer that starts at or before it. 0 when it is before the
    /// first layer (the start of the file). Offsets are in file order, so this is a binary search.
    static func layer(forByte position: Int, offsets: [Int]) -> Int {
        var lo = 0, hi = offsets.count            // first index whose offset is > position
        while lo < hi {
            let mid = (lo + hi) / 2
            if offsets[mid] <= position { lo = mid + 1 } else { hi = mid }
        }
        return lo
    }

    /// Where the printer is. Exact (layer and how far into it) when the printer's file is the hub's copy and the summary
    /// carries every layer's offset; else the printer's own layer number, clamped to the file's layers; else nil.
    static func position(filePosition: Int?, fileSize: Int?, printerLayer: Int?, summary s: ToolpathSummary) -> LivePrintPosition? {
        if let pos = filePosition, sameFile(printerFileSize: fileSize, summary: s),
           let offsets = s.layerOffsets, offsets.count == s.layerCount, !offsets.isEmpty, let total = s.fileBytes {
            let n = layer(forByte: pos, offsets: offsets)
            if n == 0 {
                return LivePrintPosition(layer: 1, offsetInLayer: 0, layerBytes: layerBytes(1, offsets: offsets, total: total),
                                         beforeFirstLayer: true)
            }
            return LivePrintPosition(layer: n, offsetInLayer: max(pos - offsets[n - 1], 0),
                                     layerBytes: layerBytes(n, offsets: offsets, total: total))
        }
        guard let l = printerLayer, s.layerCount > 0 else { return nil }
        return LivePrintPosition(layer: LayerReadout.clamp(max(l, 1), count: s.layerCount), offsetInLayer: nil, layerBytes: nil)
    }

    static func layerBytes(_ n: Int, offsets: [Int], total: Int) -> Int? {
        guard n >= 1, n <= offsets.count else { return nil }
        let end = n < offsets.count ? offsets[n] : total
        return end > offsets[n - 1] ? end - offsets[n - 1] : nil
    }

    /// How far through the layer's moves the printer is, in moves (0 ... `LayerMoves.count`), from the byte offset. The run
    /// printing now is the last one starting at or before the offset; inside it the moves are taken as evenly spread over
    /// its bytes (G-code lines are of similar length), up to where the next run starts. nil when the runs carry no offsets
    /// (an older hub).
    static func progress(in layer: DecodedLayer, offsetInLayer rel: Int, layerBytes: Int?) -> Double? {
        let runs = layer.runs
        guard !runs.isEmpty, runs.allSatisfy({ $0.offset != nil }) else { return nil }
        var base = 0.0
        var at: (index: Int, base: Double)?
        for (i, r) in runs.enumerated() {
            if let o = r.offset, o <= rel { at = (i, base) } else if at != nil { break }
            base += Double(max(r.points.count - 1, 0))
        }
        guard let (i, b) = at, let start = runs[i].offset else { return 0 }
        let segments = Double(max(runs[i].points.count - 1, 0))
        let end = i + 1 < runs.count ? runs[i + 1].offset : layerBytes
        guard let e = end, e > start else { return b + segments }
        let f = min(max(Double(rel - start) / Double(e - start), 0), 1)
        return b + f * segments
    }

    /// Is this printer printing (or paused on) the file the preview shows? By name without folder or extension, the same
    /// rule the printer page uses for "the file it is printing" (a Bambu names its job without `.3mf`).
    static func isPrinting(_ file: String, on p: Printer) -> Bool {
        guard p.state.isActiveJob, let job = p.job?.file, !job.isEmpty else { return false }
        return PanelLogic.fileStem(job) == PanelLogic.fileStem(file)
    }

    /// The live readout under the viewer.
    static func sentence(_ p: LivePrintPosition, of count: Int, progress: Double?, moves: Int?) -> String {
        if p.beforeFirstLayer { return "The printer is on the start of the file (heating, homing or the purge line). Layer 1 is next." }
        var s = "Printing layer \(p.layer) of \(count)"
        if p.exact, let pr = progress, let m = moves, m > 0 {
            s += ", about \(Int((min(max(pr / Double(m), 0), 1) * 100).rounded()))% through it."
        } else {
            s += "."
        }
        return s
    }

    static let notSameFile = "The file on the printer is not the same as the copy on your Mac byte for byte, so this shows the layer the printer reports, not where the nozzle is inside it."
    static let noOffsets = "Your Mac's hub did not say where each move starts in the file, so this shows the layer printing now, not where the nozzle is inside it."
    static let notPrinting = "The printer is not printing this file now, so this is the whole print."
}

/// The moves of one layer, for Orca's horizontal scrubber: every segment of every run, in the order printed. A run's
/// segments are its point-to-point moves; the jump from one run to the next is not a move here (it is a travel move,
/// shown only when travel moves are).
enum LayerMoves {
    static func count(_ layer: DecodedLayer) -> Int { layer.runs.reduce(0) { $0 + max($1.points.count - 1, 0) } }

    /// The run and the segment inside it that `progress` (in moves) falls in, and how far along that segment.
    private static func locate(_ layer: DecodedLayer, _ progress: Double) -> (run: Int, segment: Int, f: Float)? {
        let total = count(layer)
        guard total > 0 else { return nil }
        let p = min(max(progress, 0), Double(total))
        var left = p
        for (i, r) in layer.runs.enumerated() {
            let segs = max(r.points.count - 1, 0)
            if segs == 0 { continue }
            if left <= Double(segs) {
                let k = min(Int(left.rounded(.down)), segs - 1)
                return (i, k, Float(left - Double(k)))
            }
            left -= Double(segs)
        }
        return nil
    }

    /// Where the nozzle is after `progress` moves, in bed millimetres.
    static func point(_ layer: DecodedLayer, at progress: Double) -> SIMD2<Float>? {
        guard let (r, k, f) = locate(layer, progress) else { return nil }
        let pts = layer.runs[r].points
        return pts[k] + (pts[k + 1] - pts[k]) * f
    }

    /// The run being printed after `progress` moves (for the readout: its line type and speed).
    static func run(_ layer: DecodedLayer, at progress: Double) -> LayerRun? {
        locate(layer, progress).map { layer.runs[$0.run] }
    }

    /// The layer as printed up to `progress` moves: every run before, and the current run cut where the nozzle is.
    static func truncated(_ layer: DecodedLayer, at progress: Double) -> DecodedLayer {
        guard let (r, k, f) = locate(layer, progress) else {
            return DecodedLayer(number: layer.number, z: layer.z, height: layer.height, runs: [], thinned: layer.thinned)
        }
        var runs = Array(layer.runs[..<r])
        let cur = layer.runs[r]
        var pts = Array(cur.points[...k])
        let tip = cur.points[k] + (cur.points[k + 1] - cur.points[k]) * f
        if f > 0 { pts.append(tip) }
        if pts.count >= 2 {
            runs.append(LayerRun(kind: cur.kind, tool: cur.tool, width: cur.width, points: pts, style: cur.style, offset: cur.offset))
        }
        return DecodedLayer(number: layer.number, z: layer.z, height: layer.height, runs: runs, thinned: layer.thinned,
                            retracts: [])
    }

    /// "Move 120 of 2,340 · Outer wall · 60 mm/s".
    static func sentence(_ layer: DecodedLayer, at progress: Double, summary s: ToolpathSummary) -> String {
        let total = count(layer)
        let f = NumberFormatter(); f.numberStyle = .decimal
        let n = Int(min(max(progress, 0), Double(total)).rounded())
        var parts = ["Move \(f.string(from: NSNumber(value: n)) ?? "\(n)") of \(f.string(from: NSNumber(value: total)) ?? "\(total)")"]
        if let run = run(layer, at: progress) {
            switch run.kind {
            case .feature(let i) where i < s.types.count: parts.append(LayerFeatureStyle.style(for: s.types[i].name).title)
            case .travel: parts.append("Travel")
            case .wipe: parts.append("Wipe")
            default: break
            }
            if let v = run.style?.speed { parts.append(LayerColourScheme.speed.text(v)) }
        }
        return parts.joined(separator: " \u{00B7} ")
    }
}

/// Whether a print's own screen (Jobs) should open its layers following the printer: only for the print running now.
enum JobDetailLive {
    static func follows(run: PrintRun, printer p: Printer) -> LayerRequest.Live? {
        guard run.endedAt == nil, run.state == "in_progress" || run.state == "not_recorded",
              LiveLayers.isPrinting(run.file, on: p) else { return nil }
        if let a = p.job?.startedAt, abs(a.timeIntervalSince(run.startedAt)) > 6 * 3600 { return nil }
        return LayerRequest.Live(printerId: p.id, file: p.job?.file ?? run.file)
    }
}

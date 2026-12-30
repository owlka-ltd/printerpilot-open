import Foundation
import simd

// THE DECISIONS BEHIND THE LAYER PREVIEW, kept apart from SceneKit so each can be tested without a screen.
//
// Slicing worked and seeing what was sliced did not: the result screen said "A layer-by-layer preview isn't available from your
// Mac yet." This is the Preview every slicer opens on after a slice (OrcaSlicer, Bambu Studio, Cura, PrusaSlicer), so a customer
// can check a slice before committing hours of filament to it.
//
// NOTHING HERE IS INVENTED. Feature names, layer heights and Z values arrive from the G-code (hub/printerpilot_hub/
// slicer/toolpaths.py). A move whose type the G-code did not give is UNKNOWN and is drawn as unknown. A layer whose Z
// the G-code did not give is not drawn, and the screen says how many. This is read-only: nothing here sends a printer
// command and nothing writes the G-code.

// MARK: - Feature types and their colours

/// How a feature (`;TYPE:` in the G-code) is named and coloured.
///
/// NAMES are the slicer's own and are shown as written. COLOURS are a presentation choice: a palette in the spirit of
/// OrcaSlicer's Line Type colours (outer wall orange, inner wall yellow, infill red, solid infill purple, top surface
/// red, bridge blue, skirt/brim teal, support green). They were chosen here, NOT read from Orca's source, and a few
/// (bottom surface, internal bridge, support interface/transition) are this app's own. A name this table does not know
/// keeps its own name and a neutral colour; it is never moved into a known category.
enum LayerFeatureStyle {
    struct Style: Equatable {
        let title: String
        let hex: String
        let known: Bool
        /// Drawn with side faces (a wall you can see from outside), not just a flat top.
        let solid: Bool
    }

    /// Orca's own order in its legend, then everything else by length, then Unknown last.
    static let order = ["outer wall", "inner wall", "overhang wall", "sparse infill", "internal solid infill", "top surface",
                        "bottom surface", "bridge", "internal bridge", "gap infill", "skirt", "brim", "support",
                        "support interface", "support transition", "prime tower", "ironing", "custom"]

    private static let colours: [String: String] = [
        "outer wall": "#FF7D38", "inner wall": "#FFE64D", "overhang wall": "#2F5BFF", "sparse infill": "#B03029",
        "internal solid infill": "#9654CC", "top surface": "#F04040", "bottom surface": "#8C2F39", "bridge": "#4D80BA",
        "internal bridge": "#6FB3D2", "gap infill": "#FFFFFF", "skirt": "#00A98A", "brim": "#00876E", "support": "#3DDC84",
        "support interface": "#1E9E5A", "support transition": "#8BC34A", "prime tower": "#B3E3AB", "ironing": "#FF8C69",
        "custom": "#5ED194",
    ]

    /// A move that came before any `;TYPE:` comment. Distinct from an unrecognised NAME, which is the slicer's word.
    static let unknownHex = "#C8C8D0"
    static let unrecognisedHex = "#7A8794"

    static func style(for name: String?) -> Style {
        guard let name else { return Style(title: "Unknown", hex: unknownHex, known: false, solid: false) }
        let key = name.lowercased()
        if let hex = colours[key] {
            let solid = key.contains("wall") || key == "skirt" || key == "brim" || key.hasPrefix("support") || key == "prime tower"
            return Style(title: name, hex: hex, known: true, solid: solid)
        }
        return Style(title: name, hex: unrecognisedHex, known: false, solid: false)
    }

    /// Row order for the legend: the hub's index of each type, best first.
    static func legendOrder(_ types: [ToolpathSummary.TypeRow]) -> [Int] {
        func rank(_ i: Int) -> (Int, Double) {
            guard let n = types[i].name else { return (2, 0) }
            if let r = order.firstIndex(of: n.lowercased()) { return (0, Double(r)) }
            return (1, -types[i].lengthMm)
        }
        return types.indices.sorted { rank($0) < rank($1) }
    }

    /// "5.47 m" or "952 mm".
    static func lengthText(_ mm: Double) -> String {
        mm >= 1000 ? String(format: "%.2f m", mm / 1000) : String(format: "%.0f mm", mm)
    }

    /// "37 g", "126 g", or "9.4 g" under ten grams, where a tenth still matters.
    static func gramsText(_ g: Double) -> String {
        g < 10 ? String(format: "%.1f g", g) : String(format: "%.0f g", g)
    }

    /// "19.1%" or "<0.1%".
    static func shareText(_ share: Double) -> String {
        let pct = share * 100
        if pct <= 0 { return "0%" }
        return pct < 0.1 ? "<0.1%" : String(format: "%.1f%%", pct)
    }
}

// MARK: - Colour schemes and travel moves

/// What the picture is coloured by, as Orca's Preview offers (Line type, Filament, Speed, Fan, Temperature, Volumetric flow,
/// Layer height, Line width, Layer time). Each is offered only when the hub's reply carries the data for it: a scheme drawn
/// from numbers the file does not have would be a made-up picture.
enum LayerColourScheme: String, CaseIterable, Identifiable, Equatable {
    /// Orca's default: each feature (outer wall, infill...) in its own colour.
    case lineType
    /// Each run in the colour of the filament loaded in the tool that printed it, so a multi-colour print looks like the print.
    case filament
    case speed, fan, temperature, flow, layerHeight, lineWidth, layerTime

    var id: String { rawValue }
    var title: String {
        switch self {
        case .lineType: return "Line type"
        case .filament: return "Filament"
        case .speed: return "Speed"
        case .fan: return "Fan"
        case .temperature: return "Temperature"
        case .flow: return "Volumetric flow"
        case .layerHeight: return "Layer height"
        case .lineWidth: return "Line width"
        case .layerTime: return "Layer time"
        }
    }

    /// A scheme coloured along a scale of numbers (a gradient), not by category.
    var isScalar: Bool { self != .lineType && self != .filament }

    /// The unit its numbers are in, as the legend shows them.
    var unit: String {
        switch self {
        case .speed: return "mm/s"
        case .fan: return "%"
        case .temperature: return "\u{00B0}C"
        case .flow: return "mm\u{00B3}/s"
        case .layerHeight, .lineWidth: return "mm"
        case .layerTime: return "s"
        case .lineType, .filament: return ""
        }
    }

    /// The lowest and highest value the hub reports for this scheme, or nil when it reports none (then it is not offered).
    func range(_ s: ToolpathSummary) -> ClosedRange<Double>? {
        guard isScalar, let r = s.ranges else { return nil }
        let pair: [Double]?
        switch self {
        case .speed: pair = r.speed
        case .fan: pair = r.fan
        case .temperature: pair = r.temp
        case .flow: pair = r.flow
        case .layerHeight: pair = r.height
        case .lineWidth: pair = r.width
        case .layerTime: pair = r.layerTime
        case .lineType, .filament: pair = nil
        }
        guard let p = pair, p.count == 2, p[0].isFinite, p[1].isFinite, p[0] <= p[1] else { return nil }
        return p[0]...p[1]
    }

    /// Line type is always there. Filament only when the G-code names a colour for at least one tool: without one there is
    /// nothing to colour by, and a scheme drawn in a made-up colour would be a lie. Each scalar scheme only when the summary
    /// carries its range, so an older hub offers exactly what it always did.
    static func available(_ s: ToolpathSummary) -> [LayerColourScheme] {
        var out: [LayerColourScheme] = [.lineType]
        if !LayerGroup.toolColours(s).isEmpty { out.append(.filament) }
        // Per-run speed, fan, temperature and flow arrive only from a hub that says it sends them.
        let perRun: [LayerColourScheme] = s.hasScalars ? [.speed, .fan, .temperature, .flow] : []
        for c in perRun + [.layerHeight, .lineWidth, .layerTime] where c.range(s) != nil { out.append(c) }
        return out
    }

    /// The number this scheme colours a run by, or nil when the file does not give it for that run.
    func value(of run: LayerRun, in layer: DecodedLayer, summary s: ToolpathSummary) -> Double? {
        switch self {
        case .speed: return run.style?.speed
        case .fan: return run.style?.fan
        case .temperature: return run.style?.temp
        case .flow: return run.style?.flow
        case .lineWidth: return run.width
        case .layerHeight: return layer.height
        case .layerTime: return s.time(ofLayer: layer.number - 1)
        case .lineType, .filament: return nil
        }
    }

    /// The number alone at the precision its unit is read at: "0.20" for millimetres, "12.5" for flow, "95" otherwise.
    func number(_ v: Double) -> String {
        switch self {
        case .layerHeight, .lineWidth: return String(format: "%.2f", v)
        case .flow: return String(format: "%.1f", v)
        default: return String(format: "%.0f", v)
        }
    }

    /// "120 mm/s", "0.20 mm", "95%".
    func text(_ v: Double) -> String { unit == "%" ? number(v) + "%" : number(v) + " " + unit }
}

/// The colour scale for the number schemes: dark blue for the lowest, through teal, green and yellow, to red for the
/// highest, in the spirit of Orca's Preview (chosen here, not read from Orca's source). The range is cut into `bands` equal
/// steps and each step is ONE group, so the legend can show a step alone exactly as it shows a line type alone.
enum LayerGradient {
    static let bands = 12
    /// Band groups start here, apart from line types (0...), tools (100...) and travel (negative).
    static let bandBase = 200
    /// A run the file gives no number for, under a number scheme. Drawn in the neutral colour.
    static let noValue = 1001

    /// Dark blue, blue, teal, green, yellow-green, yellow, orange, orange-red, dark red.
    static let stops = ["#0B2C7A", "#1A56A8", "#1C8891", "#18B84E", "#A6E01A", "#FCE903", "#F5A20A", "#D9502B", "#941616"]

    /// Which step of the scale `v` falls in. A range with no width (every run the same) is all one step, the lowest.
    static func band(_ v: Double, in r: ClosedRange<Double>) -> Int {
        let span = r.upperBound - r.lowerBound
        guard span > 1e-9, v.isFinite else { return 0 }
        let t = min(max((v - r.lowerBound) / span, 0), 1)
        return min(Int(t * Double(bands)), bands - 1)
    }

    static func key(band: Int) -> Int { bandBase + band }
    static func band(ofKey key: Int) -> Int? { key >= bandBase && key < bandBase + bands ? key - bandBase : nil }

    /// The colour at `t` (0 lowest, 1 highest) on the scale.
    static func hex(at t: Double) -> String {
        let t = min(max(t, 0), 1) * Double(stops.count - 1)
        let i = min(Int(t), stops.count - 2), f = t - Double(i)
        let a = RibbonMesh.rgba(stops[i]), b = RibbonMesh.rgba(stops[i + 1])
        func mix(_ x: UInt8, _ y: UInt8) -> Int { Int((Double(x) + (Double(y) - Double(x)) * f).rounded()) }
        return String(format: "#%02X%02X%02X", mix(a.0, b.0), mix(a.1, b.1), mix(a.2, b.2))
    }

    /// A step's colour: the first is the scale's lowest colour, the last its highest.
    static func hex(band: Int) -> String { hex(at: Double(band) / Double(bands - 1)) }

    /// The numbers a step covers.
    static func bounds(band: Int, in r: ClosedRange<Double>) -> (Double, Double) {
        let span = r.upperBound - r.lowerBound
        return (r.lowerBound + span * Double(band) / Double(bands), r.lowerBound + span * Double(band + 1) / Double(bands))
    }

    /// One legend row's words: "40 to 55 mm/s".
    static func label(band: Int, in r: ClosedRange<Double>, scheme: LayerColourScheme) -> String {
        if r.upperBound - r.lowerBound <= 1e-9 { return scheme.text(r.lowerBound) }
        let (lo, hi) = bounds(band: band, in: r)
        return scheme.number(lo) + " to " + scheme.text(hi)
    }
}

/// How the meshes of one window are grouped, which is also what the legend can isolate. A group is one container node in the
/// scene: tapping a legend row shows that group alone.
enum LayerGroup {
    /// The hub's own numbers for the non-printing moves (`ToolpathWindow.Run.type`).
    static let travel = -1, wipe = -2
    /// The retraction markers (small crosses where the filament was pulled back), shown only when asked for.
    static let retract = -3
    static let retractHex = "#E040FB"
    /// A run whose G-code named no tool, under the filament scheme.
    static let noTool = 1000

    /// A presentation choice, like every other colour here: travel a pale blue, wipes a pale gold.
    static let travelHex = "#7FB6E8", wipeHex = "#E6C84A"

    static func isHex(_ s: String?) -> Bool {
        guard let s, s.hasPrefix("#"), s.count == 7 else { return false }
        return UInt32(s.dropFirst(), radix: 16) != nil
    }

    /// The tool's colour as the G-code gave it, else nil. `tools` first (it is what was actually printed with), then the
    /// file's own filament list.
    static func toolColour(_ tool: Int, _ s: ToolpathSummary) -> String? {
        if let c = s.tools.first(where: { $0.index == tool })?.colour, isHex(c) { return c }
        if tool >= 0, tool < s.filamentColours.count, isHex(s.filamentColours[tool]) { return s.filamentColours[tool] }
        return nil
    }

    /// Tool index -> colour, for tools that have one.
    static func toolColours(_ s: ToolpathSummary) -> [Int: String] {
        var out: [Int: String] = [:]
        for t in s.tools { if let i = t.index, let c = toolColour(i, s) { out[i] = c } }
        return out
    }

    /// Tool groups start here, so they can never be mistaken for a line type's index (0, 1, 2...) in the same dictionary.
    static let toolBase = 100

    static func toolKey(_ tool: Int?) -> Int { tool.map { toolBase + $0 } ?? noTool }

    /// One row of the filament legend.
    struct FilamentRow: Equatable {
        let key: Int
        let title: String
        let hex: String
        let lengthMm: Double
        /// Grams, nil from an older hub.
        let grams: Double?
        let share: Double
    }

    /// The filament legend: one row per tool the print used, its colour, its WEIGHT, and its share of the print by weight.
    /// A tool the G-code gave no colour for is drawn in the neutral colour, never in a guessed one.
    static func filamentRows(_ s: ToolpathSummary) -> [FilamentRow] {
        let byWeight = !s.tools.isEmpty && s.tools.allSatisfy { $0.grams != nil }
        let amount: (ToolpathSummary.Tool) -> Double = { byWeight ? ($0.grams ?? 0) : $0.lengthMm }
        let total = s.tools.reduce(0) { $0 + amount($1) }
        return s.tools
            .sorted { ($0.index ?? Int.max) < ($1.index ?? Int.max) }
            .map { t in
                FilamentRow(key: toolKey(t.index),
                            title: t.index.map { "Filament \($0 + 1)" } ?? "No tool named",
                            hex: t.index.flatMap { toolColour($0, s) } ?? LayerFeatureStyle.unrecognisedHex,
                            lengthMm: t.lengthMm, grams: t.grams, share: total > 0 ? amount(t) / total : 0)
            }
    }

    /// "191 g of filament in all", or "About 191 g of filament in all" when any part is worked out rather than the slicer's.
    /// Nil from a hub that sends no grams.
    static func filamentTotalText(_ s: ToolpathSummary) -> String? {
        guard let g = s.gramsTotal, g > 0 else { return nil }
        return "\(s.gramsEstimated == true ? "About " : "")\(LayerFeatureStyle.gramsText(g)) of filament in all"
    }
}

// MARK: - Which files have layers to show

/// The layer preview reads a slice's G-code, by the slice's job (a slice made in this session) or by the PATH of a G-code
/// file the hub already holds (a Library file, or one a finished print came from). A path with another suffix is a model,
/// which has no layers: the hub refuses it, so the app does not offer it.
enum LayerSource {
    /// The suffixes the hub's `/v1/preview/toolpaths` accepts for a path (`server.py`, `preview_toolpaths`). `.gcode.3mf` is a Bambu
    /// print file: the hub reads the plate's G-code out of it (`preview_toolpaths`, `_plate_gcode_of`). It was missing here, so no
    /// print on an H3C or A1 ever offered its layers. A plain `.3mf` is a model and stays out.
    static let gcodeSuffixes = [".gcode", ".gco", ".gc", ".gcode.3mf"]

    /// A print is matched to a Library file by NAME alone, so a file re-sliced after the print has the same name and different
    /// layers. The layer count and Z heights come from the file and would be read as what printed, so the layers are offered for
    /// a print only when the file was last changed no later than the print began. A file with no date cannot be shown to be older,
    /// so it gets no button either. (The 3D button carries the same risk and makes a much weaker claim.)
    static func canStandForThePrint(libraryUpdatedAt: Date?, printStartedAt: Date) -> Bool {
        guard let u = libraryUpdatedAt else { return false }
        return u <= printStartedAt
    }

    static func isGcode(_ path: String) -> Bool {
        let p = path.lowercased()
        return gcodeSuffixes.contains { p.hasSuffix($0) }
    }
}

/// A request to open the layer preview on a file the hub already holds, for `.sheet(item:)`.
struct LayerRequest: Identifiable, Equatable {
    let path: String
    let name: String
    /// Set when the file is the one a printer is printing: the preview follows that printer (Mainsail's live view).
    var live: Live?
    var id: String { "path:" + path + (live.map { "|live:" + $0.printerId } ?? "") }

    /// The printer to follow, and the file name it reports for the job (matched by name, as the printer page does).
    struct Live: Equatable, Hashable {
        let printerId: String
        let file: String
    }

    /// nil unless the path is a G-code file: a model has no layers, so no button is offered for it.
    init?(path: String?, name: String, live: Live? = nil) {
        guard let path, LayerSource.isGcode(path) else { return nil }
        self.path = path; self.name = name; self.live = live
    }

    /// The layers of the file a printer is printing now, following the print. nil unless the hub keeps that G-code.
    static func live(printer p: Printer, files: PrintFiles?) -> LayerRequest? {
        guard let job = p.job, p.state.isActiveJob, let kept = PrintFilesCardContent.keptGcodePath(files) else { return nil }
        return LayerRequest(path: kept, name: files?.gcode?.name ?? job.file, live: Live(printerId: p.id, file: job.file))
    }

    /// The layers of a file on the printer, from the copy the hub keeps of it; following the print when it is the one
    /// printing now.
    static func printerFile(_ f: HubFile, printer p: Printer) -> LayerRequest? {
        guard let kept = PrintFilesCardContent.keptGcodePath(f.kept) else { return nil }
        let live = PanelLogic.isPrintingFile(f.path, printer: p) ? Live(printerId: p.id, file: p.job?.file ?? f.name) : nil
        return LayerRequest(path: kept, name: f.name, live: live)
    }
}

// MARK: - The layer readout and the jump

enum LayerReadout {
    /// Orca's two-line readout: the layer number over its Z height in mm (`286` over `55.28`). A Z the G-code did not
    /// give is a dash, never 0.
    static func lines(layer: Int, z: Double?) -> (String, String) {
        (String(layer), z.map { String(format: "%.2f", $0) } ?? "\u{2014}")
    }

    static func sentence(layer: Int, of count: Int, z: Double?, height: Double?) -> String {
        var s = "Layer \(layer) of \(count)"
        if let z { s += " \u{00B7} Z \(String(format: "%.2f", z)) mm" } else { s += " \u{00B7} height not in the file" }
        if let height { s += " \u{00B7} \(String(format: "%.2f", height)) mm thick" }
        return s
    }

    /// A typed jump ("Shift+G" in Orca). nil when it is not a layer this print has.
    static func jump(_ text: String, count: Int) -> Int? {
        guard let n = Int(text.trimmingCharacters(in: .whitespaces)), n >= 1, n <= count else { return nil }
        return n
    }

    static func clamp(_ layer: Int, count: Int) -> Int { min(max(layer, 1), max(count, 1)) }

    /// The rail's top is the last layer. `fraction` is 0 at the bottom of the rail and 1 at the top.
    static func layer(forFraction fraction: Double, count: Int) -> Int {
        let f = min(max(fraction, 0), 1)
        return clamp(Int((f * Double(count - 1)).rounded()) + 1, count: count)
    }

    static func fraction(forLayer layer: Int, count: Int) -> Double {
        count <= 1 ? 1 : Double(clamp(layer, count: count) - 1) / Double(count - 1)
    }

    /// The Z BELOW which the picture is cut, for the rail's lower handle: just above the top of the layer under `low`, so
    /// that layer and everything below it are discarded and `low` itself (whose sides reach down to there) is kept. nil
    /// for layer 1, or when no layer below has a known Z: nothing is cut from below.
    static func lowClipZ(low: Int, summary: ToolpathSummary) -> Double? {
        guard low > 1 else { return nil }
        return clipZ(layer: low - 1, summary: summary)
    }

    /// The Z the GPU is given for "no lower cut".
    static let noLowerCut: Double = -1_000_000

    /// "about 4 min 10 s", "about 3 h 12 min", "about 45 s". Rounded the way a person says it.
    static func duration(_ seconds: Double) -> String {
        let t = Int(max(seconds, 0).rounded())
        if t < 60 { return "about \(max(t, 1)) s" }
        if t < 3600 { let m = t / 60, s = t % 60; return s == 0 ? "about \(m) min" : "about \(m) min \(s) s" }
        let h = t / 3600, m = (t % 3600) / 60
        return m == 0 ? "about \(h) h" : "about \(h) h \(m) min"
    }

    /// The time readout under the layer sentence: the shown layer (or band of layers), the whole print, and the caveat when
    /// the times are worked out from the file's speeds alone. nil when the hub sent no times.
    static func timeSentence(low: Int, layer: Int, summary s: ToolpathSummary) -> String? {
        // With the bottom handle at layer 1 nothing is cut from below, so the readout is the top layer's own time (as
        // Orca's is); a band's total only when the bottom handle has been raised.
        let hi = clamp(layer, count: s.layerCount)
        let lo = low > 1 ? clamp(min(low, layer), count: s.layerCount) : hi
        let times = (lo...hi).compactMap { s.time(ofLayer: $0 - 1) }
        var parts: [String] = []
        if !times.isEmpty {
            let sum = times.reduce(0, +)
            parts.append(lo == hi ? "This layer takes \(duration(sum))." : "Layers \(lo) to \(hi) take \(duration(sum)).")
        }
        if let total = s.estimatedTimeS, total > 0 { parts.append("The whole print takes \(duration(total)).") }
        guard !parts.isEmpty else { return nil }
        if s.timeSource == "feedrate" {
            parts.append("Worked out from the speeds in the file alone, so the real print usually takes longer.")
        }
        return parts.joined(separator: " ")
    }

    /// The Z the picture is cut at: the chosen layer's own Z, or the highest Z known below it when it has none.
    static func clipZ(layer: Int, summary: ToolpathSummary) -> Double? {
        var i = clamp(layer, count: summary.layerCount) - 1
        while i >= 0 {
            if let z = summary.z(ofLayer: i) { return z }
            i -= 1
        }
        return nil
    }
}

// MARK: - Honest words

enum LayerPreviewNote {
    private static func n(_ v: Int) -> String {
        let f = NumberFormatter(); f.numberStyle = .decimal
        return f.string(from: NSNumber(value: v)) ?? "\(v)"
    }

    /// The model viewer's own words ("Simplified preview: ... Full detail is kept for printing."), for moves.
    /// nil when nothing was simplified.
    static func simplified(_ s: ToolpathSummary, anyLayerThinned: Bool) -> String? {
        if let from = s.simplifiedFrom, let shown = s.moves, from > shown {
            return "Simplified preview: showing \(n(shown)) of \(n(from)) moves. Full detail is kept for printing."
        }
        if anyLayerThinned {
            return "Simplified preview: some layers show fewer points than the file has. Full detail is kept for printing."
        }
        return nil
    }

    static func loading(loaded: Int, of count: Int) -> String { "Loading layers: \(loaded) of \(count)" }

    static func notLoadedYet(loaded: Int) -> String { "Layers above \(loaded) are still loading." }

    static func noHeights(_ count: Int) -> String {
        "\(count) layer\(count == 1 ? " has" : "s have") no height in this file, so \(count == 1 ? "it isn't" : "they aren't") drawn."
    }

    static let emptyLayer = "Nothing is printed in this layer."

    static let noBed = "This file doesn't say where the bed is, so no plate is drawn."

    static let incomplete = "The hub stopped reading this file early because it is very large, so the top layers may be missing."

    static func unreadable(_ count: Int) -> String {
        "\(count) layer\(count == 1 ? "" : "s") from the hub couldn't be read and \(count == 1 ? "is" : "are") left out."
    }

    static func stopped(after loaded: Int, why: String) -> String {
        "Layers after \(loaded) couldn't be loaded. \(why)"
    }

    static let oldHub = "Your Mac's PrinterPilot hub is too old to show layers. Update it on your Mac and open this again."

    /// While the hub reads a big file in the background: "Reading the file: 43%".
    static func reading(_ progress: Double?) -> String {
        guard let p = progress, p.isFinite else { return "Reading the file" }
        return "Reading the file: \(Int((min(max(p, 0), 1) * 100).rounded(.down)))%"
    }

    static let stalled = "The hub stopped making progress reading this file. Try again, or open it on your Mac."
}

// MARK: - Decoding a window

/// What the hub says a run was printed at (a window asked for `scalars`). Any of them nil when the file did not say.
struct RunStyle: Equatable {
    var speed: Double?
    var fan: Double?
    var temp: Double?
    var flow: Double?

    /// From one row of a layer's `styles` table, `[speed, fan, temp, flow]`.
    init?(row: [Double?]?) {
        guard let row else { return nil }
        func at(_ i: Int) -> Double? { i < row.count ? row[i] : nil }
        speed = at(0); fan = at(1); temp = at(2); flow = at(3)
    }
    init(speed: Double? = nil, fan: Double? = nil, temp: Double? = nil, flow: Double? = nil) {
        self.speed = speed; self.fan = fan; self.temp = temp; self.flow = flow
    }
}

/// One run of moves, decoded: the same type and tool throughout.
struct LayerRun: Equatable {
    enum Kind: Equatable { case feature(Int), travel, wipe }
    let kind: Kind
    let tool: Int?
    let width: Double?
    /// Bed coordinates, millimetres.
    let points: [SIMD2<Float>]
    /// Speed, fan, temperature and flow, when the hub sent them.
    var style: RunStyle? = nil
    /// Where the run starts in the file, in bytes from its layer's start, when the hub said (see `ToolpathWindow.Run.offset`).
    var offset: Int? = nil
}

struct DecodedLayer: Equatable {
    let number: Int
    let z: Double?
    let height: Double?
    let runs: [LayerRun]
    let thinned: Bool
    /// Where each retraction in the layer happened, bed millimetres. Empty when the hub sent none.
    var retracts: [SIMD2<Float>] = []

    /// This layer with the runs of its next part after its own: a layer too big for one hub reply arrives in parts, each a
    /// layer of its own runs, in file order.
    func merged(with next: DecodedLayer) -> DecodedLayer {
        DecodedLayer(number: number, z: z ?? next.z, height: height ?? next.height, runs: runs + next.runs,
                     thinned: thinned || next.thinned, retracts: retracts + next.retracts)
    }
}

enum LayerDecoder {
    /// A wire layer as runs of bed-coordinate points, or nil when it does not add up (a bad layer is left out and
    /// counted, never drawn as garbage and never a crash: this is a preview).
    static func decode(_ layer: ToolpathWindow.Layer, summary: ToolpathSummary) -> DecodedLayer? {
        guard let data = Data(base64Encoded: layer.points), summary.origin.count == 2, summary.unit > 0 else { return nil }
        let total = layer.runs.reduce(0) { $0 + $1.count }
        guard layer.runs.allSatisfy({ $0.count >= 2 }), data.count == total * 4 else { return nil }
        let ox = Float(summary.origin[0]), oy = Float(summary.origin[1]), u = Float(summary.unit)
        var runs: [LayerRun] = []
        var at = 0
        let ok: Bool = data.withUnsafeBytes { raw in
            for r in layer.runs {
                let kind: LayerRun.Kind
                switch r.type {
                case -1: kind = .travel
                case -2: kind = .wipe
                case 0..<summary.types.count: kind = .feature(r.type)
                default: return false
                }
                var pts: [SIMD2<Float>] = []
                pts.reserveCapacity(r.count)
                for i in 0..<r.count {
                    let x = raw.loadUnaligned(fromByteOffset: (at + i) * 4, as: UInt16.self).littleEndian
                    let y = raw.loadUnaligned(fromByteOffset: (at + i) * 4 + 2, as: UInt16.self).littleEndian
                    pts.append(SIMD2(ox + Float(x) * u, oy + Float(y) * u))
                }
                let style = r.style.flatMap { i in layer.styles.flatMap { i >= 0 && i < $0.count ? RunStyle(row: $0[i]) : nil } }
                runs.append(LayerRun(kind: kind, tool: r.tool >= 0 ? r.tool : nil, width: r.width, points: pts, style: style,
                                     offset: r.offset))
                at += r.count
            }
            return true
        }
        guard ok, layer.n >= 1, layer.n <= summary.layerCount else { return nil }
        return DecodedLayer(number: layer.n, z: summary.z(ofLayer: layer.n - 1), height: summary.height(ofLayer: layer.n - 1),
                            runs: runs, thinned: layer.simplified == true,
                            retracts: layer.retracts.map { points(base64: $0, summary: summary) } ?? [])
    }

    /// A base64 run of little-endian uint16 x, y pairs as bed millimetres. A blob that is not whole pairs yields nothing:
    /// a marker in the wrong place is worse than no marker.
    static func points(base64: String, summary: ToolpathSummary) -> [SIMD2<Float>] {
        guard let data = Data(base64Encoded: base64), data.count % 4 == 0, summary.origin.count == 2, summary.unit > 0 else { return [] }
        let ox = Float(summary.origin[0]), oy = Float(summary.origin[1]), u = Float(summary.unit)
        return data.withUnsafeBytes { raw in
            (0..<(data.count / 4)).map { i in
                let x = raw.loadUnaligned(fromByteOffset: i * 4, as: UInt16.self).littleEndian
                let y = raw.loadUnaligned(fromByteOffset: i * 4 + 2, as: UInt16.self).littleEndian
                return SIMD2(ox + Float(x) * u, oy + Float(y) * u)
            }
        }
    }
}

// MARK: - Meshes

/// Vertex data for one group: position, a normal for the lights, and a baked colour, so one draw call carries every layer
/// of a group.
///
/// LIT, NOT FLAT. Each ribbon's normals lean outward at its edges: the top corners point up and a little out, the bottom
/// corners straight out and a little down. The lights then shade a ribbon as a rounded bead, as Orca draws its extrusions,
/// so a wall reads as a wall from any side. Sharing the corners between the top and the sides keeps the vertex count of
/// the unlit version (8 per segment with sides, 4 without), and the normal and colour are half floats, so a vertex is 28
/// bytes as before: the lighting costs no memory.
struct RibbonMesh {
    /// Position in full floats; normal and colour in half floats (four each, the fourth unused / alpha), so a vertex is
    /// 12 + 8 + 8 = 28 bytes. Measured on the simulator: SceneKit draws NOTHING for a geometry whose colour source is
    /// four bytes (`UInt8`), so half floats are the compact form it accepts.
    struct Vertex {
        var x: Float; var y: Float; var z: Float
        var nx: Float16; var ny: Float16; var nz: Float16; var nw: Float16
        var cr: Float16; var cg: Float16; var cb: Float16; var ca: Float16
        init(x: Float, y: Float, z: Float, normal n: SIMD3<Float>, r: Float, g: Float, b: Float) {
            self.x = x; self.y = y; self.z = z
            nx = Float16(n.x); ny = Float16(n.y); nz = Float16(n.z); nw = 0
            cr = Float16(r); cg = Float16(g); cb = Float16(b); ca = 1
        }
        var r: Float { Float(cr) }
        var g: Float { Float(cg) }
        var b: Float { Float(cb) }
        var a: Float { Float(ca) }
        var normal: SIMD3<Float> { SIMD3(Float(nx), Float(ny), Float(nz)) }
    }
    private(set) var vertices: [Vertex] = []
    private(set) var indices: [UInt32] = []
    var isEmpty: Bool { indices.isEmpty }
    var segmentCount = 0

    /// Above this many printing segments in a print, sides are dropped and only flat tops are drawn, so a very large
    /// print still fits a phone's memory. A drawing choice, not a change to the data. Unchanged by the lighting: a vertex is
    /// still 28 bytes, so 500,000 segments with sides are about 150 MB of vertex and index data, as before.
    static let sidesBudget = 500_000

    static func rgba(_ hex: String) -> (UInt8, UInt8, UInt8) {
        guard hex.hasPrefix("#"), hex.count == 7, let v = UInt32(hex.dropFirst(), radix: 16) else { return (200, 200, 208) }
        return (UInt8((v >> 16) & 0xFF), UInt8((v >> 8) & 0xFF), UInt8(v & 0xFF))
    }

    /// How far an edge normal leans outward: the top corners `up + out * topLean`, the bottom corners `out - up * bottomLean`.
    static let topLean: Float = 0.7, bottomLean: Float = 0.25
    /// The bottom edge is drawn a little darker, as the crease between two layers is.
    static let bottomShade: Float = 0.8

    /// Adds a polyline as flat ribbons at height `z`, `width` wide. `centre` is the bed point that sits at the scene
    /// origin. Scene axes: x = bed x, y = up, z = minus bed y (the back of the bed is away from the camera).
    /// `thickness` > 0 and `sides` give each ribbon two side faces down to `z - thickness`.
    mutating func add(points: [SIMD2<Float>], z: Float, width: Float, thickness: Float?, sides: Bool,
                      hex: String, centre: SIMD2<Float>) {
        guard points.count >= 2 else { return }
        let (r, g, b) = Self.rgba(hex)
        let half = max(width, 0.05) / 2
        let drawSides = sides && (thickness ?? 0) > 0
        let (fr, fg, fb) = (Float(r) / 255, Float(g) / 255, Float(b) / 255)
        let dim = Self.bottomShade
        let up = SIMD3<Float>(0, 1, 0)
        for i in 1..<points.count {
            let a = points[i - 1], c = points[i]
            let d = c - a
            let len = simd_length(d)
            guard len > 1e-4 else { continue }
            let dir = d / len
            let side = SIMD2<Float>(-dir.y, dir.x)
            let n = side * half
            // The outward direction of the +n edge, in scene axes (bed y is scene -z).
            let out = SIMD3<Float>(side.x, 0, -side.y)
            // Each end is pushed out by half a width so a corner between two ribbons has no notch.
            let a0 = a - dir * half * 0.9, c0 = c + dir * half * 0.9
            let corners = [a0 + n, a0 - n, c0 - n, c0 + n]
            // Which way each corner faces: 0 and 3 are on the +n edge, 1 and 2 on the -n edge.
            let outs = [out, -out, -out, out]
            let base = UInt32(vertices.count)
            for (k, p) in corners.enumerated() {
                let nrm = drawSides ? simd_normalize(up + outs[k] * Self.topLean) : up
                vertices.append(Vertex(x: p.x - centre.x, y: z, z: -(p.y - centre.y), normal: nrm, r: fr, g: fg, b: fb))
            }
            indices += [base, base + 1, base + 2, base, base + 2, base + 3]
            if drawSides, let t = thickness {
                let y0 = z - t
                for (k, p) in corners.enumerated() {
                    let nrm = simd_normalize(outs[k] - up * Self.bottomLean)
                    vertices.append(Vertex(x: p.x - centre.x, y: y0, z: -(p.y - centre.y), normal: nrm, r: fr * dim, g: fg * dim, b: fb * dim))
                }
                // corners: 0 = a+n, 1 = a-n, 2 = c-n, 3 = c+n; lower copies are base+4 ... base+7
                indices += [base, base + 4, base + 7, base, base + 7, base + 3]          // the +n side
                indices += [base + 1, base + 2, base + 6, base + 1, base + 6, base + 5]  // the -n side
            }
            segmentCount += 1
        }
    }

    func vertexData() -> Data { vertices.withUnsafeBufferPointer { Data(buffer: $0) } }
    func indexData() -> Data { indices.withUnsafeBufferPointer { Data(buffer: $0) } }
    static let stride = MemoryLayout<Vertex>.stride
    static let normalOffset = MemoryLayout<Vertex>.offset(of: \.nx)!
    static let colourOffset = MemoryLayout<Vertex>.offset(of: \.cr)!
}

enum LayerMeshBuilder {
    /// One window's layers as one mesh per group. Travel and wipe are not drawn here unless asked for: they are off by
    /// default, as in Orca. A layer with no known Z is skipped and counted in `skippedNoZ`.
    /// `scheme` chooses what each mesh is keyed and coloured by: the feature (line type), the tool (filament), or a step of
    /// a number scale (speed, fan, temperature, flow, layer height, line width, layer time; keys `LayerGradient.key(band:)`,
    /// and `LayerGradient.noValue` for a run the file gives no number for). `travel` says the window was asked for
    /// non-printing moves, which go to their own meshes (keys `LayerGroup.travel` / `.wipe`) as thin flat lines; without it
    /// they are not drawn even if a hub sent them.
    static func build(layers: [DecodedLayer], summary: ToolpathSummary, centre: SIMD2<Float>, sides: Bool,
                      scheme: LayerColourScheme = .lineType, travel: Bool = false)
        -> (meshes: [Int: RibbonMesh], skippedNoZ: Int) {
        var meshes: [Int: RibbonMesh] = [:]
        var skipped = 0
        let range = scheme.range(summary)
        for L in layers {
            guard let z = L.z else { skipped += 1; continue }
            for run in L.runs {
                switch run.kind {
                case .feature(let idx):
                    let style = LayerFeatureStyle.style(for: summary.types[idx].name)
                    let (key, hex) = group(of: run, in: L, feature: idx, style: style, scheme: scheme, range: range, summary: summary)
                    meshes[key, default: RibbonMesh()].add(
                        points: run.points, z: Float(z), width: Float(run.width ?? 0.45), thickness: L.height.map(Float.init),
                        sides: sides && style.solid, hex: hex, centre: centre)
                case .travel, .wipe:
                    guard travel else { continue }
                    let isWipe = run.kind == .wipe
                    meshes[isWipe ? LayerGroup.wipe : LayerGroup.travel, default: RibbonMesh()].add(
                        points: run.points, z: Float(z), width: 0.12, thickness: nil, sides: false,
                        hex: isWipe ? LayerGroup.wipeHex : LayerGroup.travelHex, centre: centre)
                }
            }
            // A small pink cross on top of the layer at each retraction. Built always (a few bytes each) and shown only
            // when the customer turns the markers on, so the toggle costs no rebuild.
            for p in L.retracts {
                for d in retractCross {
                    meshes[LayerGroup.retract, default: RibbonMesh()].add(
                        points: [p - d, p + d], z: Float(z) + 0.05, width: 0.35, thickness: nil, sides: false,
                        hex: LayerGroup.retractHex, centre: centre)
                }
            }
        }
        return (meshes, skipped)
    }

    /// The two arms of a retraction marker, each 1.6 mm long.
    static let retractCross: [SIMD2<Float>] = [SIMD2(0.57, 0.57), SIMD2(0.57, -0.57)]

    /// The group a printing run goes in under `scheme`, and its colour.
    static func group(of run: LayerRun, in layer: DecodedLayer, feature idx: Int, style: LayerFeatureStyle.Style,
                      scheme: LayerColourScheme, range: ClosedRange<Double>?, summary: ToolpathSummary) -> (Int, String) {
        switch scheme {
        case .lineType: return (idx, style.hex)
        case .filament:
            return (LayerGroup.toolKey(run.tool), run.tool.flatMap { LayerGroup.toolColour($0, summary) } ?? LayerFeatureStyle.unrecognisedHex)
        default:
            guard let range, let v = scheme.value(of: run, in: layer, summary: summary) else {
                return (LayerGradient.noValue, LayerFeatureStyle.unrecognisedHex)
            }
            let band = LayerGradient.band(v, in: range)
            return (LayerGradient.key(band: band), LayerGradient.hex(band: band))
        }
    }
}

// MARK: - Framing

/// Where the print sits and how to frame it. Pure geometry from the summary.
struct LayerFraming: Equatable {
    /// The bed point that becomes the scene origin: the middle of the bed the file declares, else the middle of the print.
    let centre: SIMD2<Float>
    /// The plate to draw, from the file's own printable area. nil when the file did not say.
    let plate: PlateSpec?
    /// Radius of a sphere holding the whole print, and the point it is centred on, in scene coordinates.
    let modelRadius: Float
    let modelCentre: SIMD3<Float>
    /// Radius holding the plate as well, for how far the camera may go.
    let sceneRadius: Float

    static func make(_ s: ToolpathSummary) -> LayerFraming {
        let b = s.bounds ?? [0, 0, 0, 0]
        let topZ = Float((0..<s.layerCount).compactMap { s.z(ofLayer: $0) }.max() ?? 0)
        var centre = SIMD2<Float>(Float((b[0] + b[2]) / 2), Float((b[1] + b[3]) / 2))
        var plate: PlateSpec?
        if let bed = s.bed, bed.count == 4, bed[2] > bed[0], bed[3] > bed[1] {
            centre = SIMD2(Float((bed[0] + bed[2]) / 2), Float((bed[1] + bed[3]) / 2))
            plate = PlateSpec(width: bed[2] - bed[0], depth: bed[3] - bed[1], source: .slice)
        }
        let w = Float(b[2] - b[0]), d = Float(b[3] - b[1])
        let mc = SIMD3<Float>(Float((b[0] + b[2]) / 2) - centre.x, topZ / 2, -(Float((b[1] + b[3]) / 2) - centre.y))
        let mr = max(20, (w * w + d * d + topZ * topZ).squareRoot() / 2)
        var sr = mr
        if let p = plate { sr = max(sr, Float((p.width * p.width + p.depth * p.depth).squareRoot() / 2)) }
        return LayerFraming(centre: centre, plate: plate, modelRadius: mr, modelCentre: mc, sceneRadius: sr)
    }

    var homeCamera: ViewerCamera {
        var c = ViewerCamera.framing(radius: modelRadius)
        c.target = modelCentre
        return c
    }
}

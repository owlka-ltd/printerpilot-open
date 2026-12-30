import Foundation
import SwiftUI

/// MODEL WORK, in words: what is inside a model in the Library, and the changes the hub can make to a 3MF (stretch a part along
/// an axis, cut a hex or round hole in it). The phone's twin of the Mac app's `desktop/src-tauri/src/modelwork.rs`, which is the
/// SPEC: every sentence, number and default below is ported from it.
///
/// THE RULES THIS KEEPS (the Mac's, unchanged):
///  * Nothing is drawn that the hub did not report. A part with no volume says "Not given", never a number.
///  * A refusal is quoted, not diagnosed: the hub's `reason` then `fix`, untouched, however long.
///  * A failing part does not take the screen: it is a row that says so, the others draw.
///  * What was typed is held as TEXT and parsed here, once, when "Make the change" is tapped; a bad number is refused in words
///    BEFORE any request.
///  * Nothing runs on load. Inspect begins at the tap on "Look inside", edit at "Make the change". Never on a timer or a retry.
///  * It touches no printer. It has no Start, Pause or Cancel.
///  * It does not ask for the "object" frame, and offers no rotation, attach tolerance or explicit zone (the Mac does not).
///  * An STL is looked inside but not edited: `stlCannotEdit`.
enum ModelWork {
    /// The most steps the hub takes in one edit (`meshwork.MAX_STEPS`).
    static let maxSteps = 8

    static let libraryEmptyTitle = "No models yet"
    static let libraryEmptyMessage = "Add a 3MF or STL model to your PrinterPilot Library, then come back to look inside it."
    static let stlCannotEdit = "Only a 3MF model can be changed here, because an STL has no separate parts or colours to keep."
    static let noPartToChange = "This model has no part that can be stretched or cut into."
    /// What is said when the app stopped waiting for an EDIT. The hub is not told to stop: it may finish and save the new model,
    /// and a retry made now would make a second one.
    static let editNoAnswer = "The hub did not answer in time, and it may still be working on the change. Look in your Library before trying again: if it finishes, the new model appears there."
    static let tooOld = "This hub is too old to look inside models. Update PrinterPilot on your Mac."

    static func slicerNote(_ version: String) -> String {
        "Saved by a newer Bambu Studio (\(version)) than Orca's command line accepts; it needs a version stamp before slicing."
    }

    static func othersNote(_ n: Int) -> String {
        let these = n == 1 ? "1 other item" : "\(n) other items"
        return "\(these) in your Library \(n == 1 ? "is" : "are") not listed: only STL and 3MF models can be looked inside."
    }

    // MARK: numbers, as words

    /// 208436 -> "208,436".
    static func thousands(_ n: Int) -> String {
        let s = String(abs(n))
        var out = ""
        for (i, ch) in s.enumerated() {
            if i > 0 && (s.count - i) % 3 == 0 { out.append(",") }
            out.append(ch)
        }
        return n < 0 ? "-" + out : out
    }

    static func mm(_ v: Double) -> String { String(format: "%.1f", v) }

    /// [120, 162.648, 10.554] -> "120.0 × 162.6 × 10.6 mm". nil when the hub did not give three numbers.
    static func sizeText(_ size: [Double]) -> String? {
        guard size.count == 3, size.allSatisfy(\.isFinite) else { return nil }
        return "\(mm(size[0])) × \(mm(size[1])) × \(mm(size[2])) mm"
    }

    static func volumeText(_ mm3: Double) -> String { String(format: "%.1f cm³", mm3 / 1000) }
    static func areaText(_ mm2: Double) -> String { String(format: "%.1f cm²", mm2 / 100) }

    /// "x 68.0 to 188.0 · y 46.7 to 209.3 · z 0.0 to 6.9 mm": where a part lies, so a hole's centre can be read off.
    static func boundsText(_ b: ModelBBox) -> String? {
        guard b.min.count == 3, b.max.count == 3, (b.min + b.max).allSatisfy(\.isFinite) else { return nil }
        let parts = ["x", "y", "z"].enumerated().map { "\($1) \(mm(b.min[$0])) to \(mm(b.max[$0]))" }
        return parts.joined(separator: " · ") + " mm"
    }

    static func plural(_ n: Int, _ one: String, _ many: String) -> String { "\(thousands(n)) \(n == 1 ? one : many)" }

    /// A colour the screen will paint. Only `#RRGGBB` passes.
    static func cleanColour(_ c: String?) -> String? {
        guard let c, c.count == 7, c.hasPrefix("#"), c.dropFirst().allSatisfy(\.isHexDigit) else { return nil }
        return c.uppercased()
    }

    static func color(hex: String?) -> Color? {
        guard let h = cleanColour(hex), let v = UInt32(h.dropFirst(), radix: 16) else { return nil }
        return Color(red: Double((v >> 16) & 255) / 255, green: Double((v >> 8) & 255) / 255, blue: Double(v & 255) / 255)
    }

    // MARK: the Library

    struct Choice: Equatable, Identifiable, Sendable {
        var id: String
        var name: String
        /// "3MF" or "STL"; empty when the hub gave no file to read it from.
        var format: String
        /// The hub's own words about the file.
        var detail: String
        /// Why this model cannot be looked inside, in the hub's words; nil when it can.
        var problem: String?
        /// The Library file's path on the hub, for its picture. Nil for a bookmark.
        var path: String? = nil
        var kind: String? = nil
        var isThreeMF: Bool { format == "3MF" }
    }

    struct LibraryView: Equatable {
        var countText: String
        var models: [Choice]
        var othersNote: String?
        var emptyTitle: String?
        var emptyMessage: String?
        /// STEP files in the Library: not looked inside (they are not meshes), but each can be MADE PRINTABLE (plan E5).
        var stepFiles: [Choice] = []
    }

    static func isStep(path: String) -> Bool {
        let p = path.lowercased()
        return p.hasSuffix(".step") || p.hasSuffix(".stp")
    }

    static let stepWords = "A STEP file is a CAD drawing, not a printable model. Make printable turns it into an STL saved beside it in your Library; the STEP file is not changed."

    static func formatOf(path: String) -> String? {
        let p = path.lowercased()
        if p.hasSuffix(".3mf") { return "3MF" }
        if p.hasSuffix(".stl") { return "STL" }
        return nil
    }

    /// The Library's models that can be looked inside, in the hub's order, and a sentence for what is not listed. A model whose
    /// file has gone stays listed with the hub's own words and cannot be opened (a model the app hides is a model the customer
    /// thinks is lost). Anything whose kind is not "model", or whose file is not an STL or 3MF, is counted, not dropped silently.
    static func libraryView(_ items: [LibraryItem]) -> LibraryView {
        var models: [Choice] = []
        var steps: [Choice] = []
        var others = 0
        for it in items {
            guard it.kind == "model" else { others += 1; continue }
            let detail = it.detail ?? ""
            guard let path = it.path, !path.isEmpty else {
                models.append(Choice(id: it.id, name: it.name, format: "", detail: detail,
                                     problem: detail.isEmpty ? "The hub did not give a file for this model." : detail))
                continue
            }
            if let f = formatOf(path: path) {
                models.append(Choice(id: it.id, name: it.name, format: f, detail: detail, problem: nil, path: path,
                                     kind: f.lowercased()))
            } else if isStep(path: path) {
                steps.append(Choice(id: it.id, name: it.name, format: "STEP", detail: detail, problem: nil, path: path, kind: "step"))
            } else {
                others += 1
            }
        }
        let usable = models.filter { $0.problem == nil }.count
        let count: String
        switch usable {
        case 0: count = "No models to look inside"
        case 1: count = "1 model you can look inside"
        default: count = "\(usable) models you can look inside"
        }
        return LibraryView(countText: count, models: models, othersNote: others > 0 ? othersNote(others) : nil,
                           emptyTitle: models.isEmpty && steps.isEmpty ? libraryEmptyTitle : nil,
                           emptyMessage: models.isEmpty && steps.isEmpty ? libraryEmptyMessage : nil, stepFiles: steps)
    }

    /// The Library model a file on screen IS, found by its hub-side path. nil when it is not in the Library.
    static func choice(forHubPath path: String, in items: [LibraryItem]) -> Choice? {
        guard let it = items.first(where: { $0.kind == "model" && $0.path == path }) else { return nil }
        return libraryView([it]).models.first
    }

    static func notInLibraryWords(_ name: String) -> String {
        let n = name.isEmpty ? "This file" : name
        return "\(n) is not in your Library, so there is no model to look inside. Add it to your Library first, then open this again."
    }

    // MARK: the inspection

    struct Tile: Equatable, Identifiable { var id: String; var label: String; var value: String }

    struct ColourRow: Equatable, Identifiable {
        var id: String { label }
        /// "Extruder 2", or "No colour assigned".
        var label: String
        var colour: String?
        var area: String
        var faces: String
    }

    struct PartRow: Equatable, Identifiable {
        var id: Int
        var index: Int?
        var name: String
        /// Said only for what is NOT an ordinary printed part: "Modifier", "Not printed".
        var role: String?
        var size: String?
        var bounds: String?
        var faces: String?
        var volume: String
        var watertight: Bool?
        var gaps: String?
        var extruder: String?
        var colour: String?
        var colours: [ColourRow]
        var approximate: String?
        /// The app could not read this one part. The others are drawn.
        var unreadable: String?
    }

    struct FormChoice: Equatable, Identifiable { var value: String; var label: String; var id: String { value } }

    struct AxisChoice: Equatable, Identifiable {
        var value: String
        var label: String
        /// The two SIDEWAYS axes of a hole along this one, in the order the hub wants its centre.
        var acrossLabel: String
        var upLabel: String
        var id: String { value }
    }

    struct EditForm: Equatable {
        var maxSteps: Int
        var parts: [FormChoice]
        var axes: [AxisChoice]
        var extruders: [FormChoice]
    }

    struct InspectView: Equatable {
        var title: String
        var subtitle: String?
        var frameNote: String
        var tiles: [Tile]
        var colours: [ColourRow]
        var parts: [PartRow]
        var warnings: [String]
        var notes: [String]
        var slicerNote: String?
        /// Some when this model can be changed: only a 3MF, and only when it has a part the hub will cut or stretch.
        var edit: EditForm?
        /// Said instead of an edit form when there is none.
        var cannotEdit: String?
    }

    static func colourRows(_ map: [String: ModelColourUse]) -> [ColourRow] {
        // Extruders in number order; anything that is not a number ("unassigned") after them.
        let keys = map.keys.sorted { a, b in
            switch (Int(a), Int(b)) {
            case let (x?, y?): return x < y
            case (_?, nil): return true
            case (nil, _?): return false
            default: return a < b
            }
        }
        return keys.map { k in
            let u = map[k]!
            let label: String
            if let n = Int(k) { label = "Extruder \(n)" } else if k == "unassigned" { label = "No colour assigned" } else { label = k }
            return ColourRow(label: label, colour: cleanColour(u.colour),
                             area: u.areaPlateMm2.flatMap { $0.isFinite ? areaText($0) : nil } ?? "",
                             faces: u.triangles.map { plural($0, "face", "faces") } ?? "")
        }
    }

    static func roleWord(_ role: String, printable: Bool?) -> String? {
        let base: String?
        switch role {
        case "normal_part", "": base = nil
        case "negative_part": base = "Negative part"
        case "modifier": base = "Modifier"
        case "support_blocker": base = "Support blocker"
        case "support_enforcer": base = "Support enforcer"
        default:
            let t = role.replacingOccurrences(of: "_", with: " ")
            base = t.prefix(1).uppercased() + t.dropFirst()
        }
        if base == nil, printable == false { return "Not printed" }
        return base
    }

    /// One part, or a row that says this one could not be read.
    static func partRow(_ lossy: ModelLossy<ModelPart>, position: Int) -> PartRow {
        guard let p = lossy.value else {
            return PartRow(id: position, index: nil, name: lossy.name ?? "Part \(position + 1)", role: nil, size: nil, bounds: nil,
                           faces: nil, volume: "", watertight: nil, gaps: nil, extruder: nil, colour: nil, colours: [],
                           approximate: nil,
                           unreadable: "The hub's report on this part could not be read. The other parts are shown.")
        }
        var gaps: [String] = []
        if p.openEdges > 0 { gaps.append(plural(p.openEdges, "open edge", "open edges")) }
        if p.nonManifoldEdges > 0 { gaps.append("\(plural(p.nonManifoldEdges, "edge", "edges")) shared by more than two faces") }
        if p.inconsistentEdges > 0 { gaps.append("\(plural(p.inconsistentEdges, "face", "faces")) turned the wrong way") }
        var approx: String?
        if p.areaIsApproximate {
            approx = p.splitPaintedTriangles == 0
                ? "Areas are approximate."
                : "Areas are approximate: \(plural(p.splitPaintedTriangles, "triangle is", "triangles are")) hand-painted."
        }
        return PartRow(
            id: position, index: p.index, name: p.name.isEmpty ? "Part \(position + 1)" : p.name,
            role: roleWord(p.role, printable: p.printable),
            size: p.bboxPlateMm.flatMap { sizeText($0.size) }, bounds: p.bboxPlateMm.flatMap(boundsText),
            faces: p.triangles.map { plural($0, "face", "faces") },
            // The hub gives a volume only for a watertight part. Absent is "Not given", not zero.
            volume: p.volumePlateMm3.flatMap { $0.isFinite ? volumeText($0) : nil } ?? "Not given",
            watertight: p.watertight, gaps: gaps.isEmpty ? nil : gaps.joined(separator: ", "),
            extruder: p.extruder.map { "Extruder \($0)" }, colour: cleanColour(p.colour),
            colours: colourRows(p.coloursUsed), approximate: approx, unreadable: nil)
    }

    static let axes: [AxisChoice] = [
        // A hole along an axis is placed by the other two, in ascending axis order: the hub's `at=(u, v)`.
        AxisChoice(value: "x", label: "x", acrossLabel: "Centre along y (mm)", upLabel: "Centre along z (mm)"),
        AxisChoice(value: "y", label: "y", acrossLabel: "Centre along x (mm)", upLabel: "Centre along z (mm)"),
        AxisChoice(value: "z", label: "z (height)", acrossLabel: "Centre along x (mm)", upLabel: "Centre along y (mm)"),
    ]

    static func editForm(_ r: ModelReport) -> EditForm? {
        let parts: [FormChoice] = r.parts.compactMap(\.value)
            .filter { $0.role == "normal_part" && $0.printable != false }
            .compactMap { p in p.index.map { FormChoice(value: String($0), label: "\($0). \(p.name)") } }
        if parts.isEmpty { return nil }
        let extruders = r.filamentColours.enumerated().map { i, c -> FormChoice in
            if let hex = cleanColour(c) { return FormChoice(value: String(i + 1), label: "Extruder \(i + 1) (\(hex))") }
            return FormChoice(value: String(i + 1), label: "Extruder \(i + 1)")
        }
        return EditForm(maxSteps: maxSteps, parts: parts, axes: axes, extruders: extruders)
    }

    /// What the hub's report says, drawn. `modelName` is the Library's name for the model, the title if the report has none.
    static func inspectView(_ r: ModelReport, modelName: String) -> InspectView {
        var tiles: [Tile] = []
        if let n = r.partCount {
            var value = String(n)
            if let p = r.printingPartCount, p != n { value = "\(p) print, \(n) in all" }
            tiles.append(Tile(id: "parts", label: n == 1 ? "Part" : "Parts", value: value))
        }
        if let s = r.bboxPlateMm.flatMap({ sizeText($0.size) }) { tiles.append(Tile(id: "size", label: "Size", value: s)) }
        if let t = r.triangles { tiles.append(Tile(id: "faces", label: "Faces", value: thousands(t))) }
        if let v = r.volumePlateMm3, v.isFinite {
            tiles.append(Tile(id: "volume", label: "Volume", value: volumeText(v)))
        } else if r.allWatertight == false {
            // The hub gives no total volume when a part has gaps. Said, not left blank and not guessed.
            tiles.append(Tile(id: "volume", label: "Volume", value: "Not given"))
        }
        switch r.allWatertight {
        case true?: tiles.append(Tile(id: "watertight", label: "Watertight", value: "Every part is watertight"))
        case false?: tiles.append(Tile(id: "watertight", label: "Watertight", value: "Some parts are not watertight"))
        case nil: break
        }
        let format = (r.format ?? "").lowercased()
        let edit = format == "3mf" ? editForm(r) : nil
        var cannot: String?
        if edit != nil { cannot = nil }
        else if format == "stl" { cannot = stlCannotEdit }
        else if format == "3mf" { cannot = noPartToChange }
        let title = r.title ?? "", saved = r.savedBy ?? ""
        let subtitle: String?
        if !title.isEmpty && !saved.isEmpty { subtitle = "“\(title)”, made in \(saved)" }
        else if !title.isEmpty { subtitle = "“\(title)”" }
        else if !saved.isEmpty { subtitle = "Made in \(saved)" }
        else { subtitle = nil }
        let frameNote: String
        switch r.frame {
        case nil, "plate"?: frameNote = "Sizes are as the model sits on the build plate."
        case let other?: frameNote = "Sizes are measured in the \(other) frame."
        }
        return InspectView(
            title: r.file.isEmpty ? modelName : r.file, subtitle: subtitle, frameNote: frameNote, tiles: tiles,
            colours: colourRows(r.coloursUsed), parts: r.parts.enumerated().map { partRow($1, position: $0) },
            warnings: r.warnings, notes: r.notes,
            slicerNote: r.slicerCliWouldRefuse ? slicerNote(r.slicerVersion ?? "unknown version") : nil,
            edit: edit, cannotEdit: cannot)
    }

    // MARK: an edit: the request

    /// What the form holds, as TEXT. Nothing here is parsed until "Make the change".
    struct Draft: Equatable, Identifiable {
        var id = UUID()
        /// "scale" or "hole".
        var op = "scale"
        var part = ""
        var axis = "z"
        /// "size" (make it this long) or "factor" (multiply it by this).
        var by = "size"
        var amount = ""
        /// "" = the hub's automatic choice of what to stretch; else an extruder number.
        var extruder = ""
        /// "auto" or "uniform".
        var zone = "auto"
        var across = ""
        var up = ""
        var size = ""
        /// "hex" or "round".
        var shape = "hex"
        /// "depth" (how deep from where it starts) or "end" (the coordinate where it stops).
        var reach = "depth"
        var distance = ""
        /// "+" or "-": which side the hole starts from.
        var direction = "+"
        var wallExtruder = ""

        /// What a new change starts as: the form's own starting text.
        static func blank(firstPart: String) -> Draft { Draft(part: firstPart) }
    }

    /// A sentence saying what is wrong with what was typed. Shown as is; nothing is sent.
    struct Refusal: Error, Equatable { var message: String }

    private static func number(_ text: String, _ n: Int, _ what: String) throws -> Double {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { throw Refusal(message: "Change \(n): \(what).") }
        guard let v = Double(t), v.isFinite else { throw Refusal(message: "Change \(n): “\(t)” is not a number. \(what).") }
        return v
    }

    private static func whole(_ text: String, _ n: Int, _ what: String) throws -> Int {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let v = UInt(t), v <= UInt(Int.max) else { throw Refusal(message: "Change \(n): “\(t)” is not a whole number. \(what).") }
        return Int(v)
    }

    /// The steps for `POST /v1/cad/model/edit`, or the first thing wrong with what was typed. Ranges are NOT judged here (a hole
    /// wider than the part, a stretch of zero): the hub judges them and says so in its own words.
    static func buildSteps(_ drafts: [Draft]) throws -> [ModelStep] {
        if drafts.isEmpty { throw Refusal(message: "Add at least one change.") }
        if drafts.count > maxSteps {
            throw Refusal(message: "That is more than \(maxSteps) changes at once. Make fewer, then make more in a second go.")
        }
        var out: [ModelStep] = []
        for (i, d) in drafts.enumerated() {
            let n = i + 1
            let axis = d.axis.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            guard ["x", "y", "z"].contains(axis) else { throw Refusal(message: "Change \(n): choose an axis, x, y or z.") }
            let part = try whole(d.part, n, "Choose a part")
            switch d.op {
            case "scale":
                var size: Double?, factor: Double?
                switch d.by {
                case "size": size = try number(d.amount, n, "Say how long, in millimetres, the part should be along that axis")
                case "factor": factor = try number(d.amount, n, "Say what to multiply its length by")
                default: throw Refusal(message: "Change \(n): choose whether to give a length or a multiple.")
                }
                var ext: Int?
                if !d.extruder.trimmingCharacters(in: .whitespaces).isEmpty { ext = try whole(d.extruder, n, "Choose an extruder") }
                var uniform = false
                switch d.zone {
                case "", "auto": break
                case "uniform": uniform = true
                default: throw Refusal(message: "Change \(n): “\(d.zone)” is not a way to choose what to stretch.")
                }
                out.append(.stretch(part: part, axis: axis, toSizeMm: size, factor: factor, stretchExtruder: ext, uniform: uniform))
            case "hole":
                let across = try number(d.across, n, "Say where the hole's centre is along the first sideways axis, in millimetres")
                let up = try number(d.up, n, "Say where the hole's centre is along the second sideways axis, in millimetres")
                let width = try number(d.size, n, "Say how wide the hole is, in millimetres")
                let shape: String
                switch d.shape {
                case "", "hex": shape = "hex"
                case "round": shape = "round"
                default: throw Refusal(message: "Change \(n): “\(d.shape)” is not a hole shape. Choose hexagon or round.")
                }
                var depth: Double?, end: Double?
                switch d.reach {
                case "depth": depth = try number(d.distance, n, "Say how deep the hole goes, in millimetres")
                case "end": end = try number(d.distance, n, "Say where along that axis the hole stops, in millimetres")
                default: throw Refusal(message: "Change \(n): choose whether to give how deep the hole goes or where it stops.")
                }
                var minus = false
                switch d.direction {
                case "", "+": break
                case "-": minus = true
                default: throw Refusal(message: "Change \(n): “\(d.direction)” is not a side to start the hole from.")
                }
                var wall: Int?
                if !d.wallExtruder.trimmingCharacters(in: .whitespaces).isEmpty { wall = try whole(d.wallExtruder, n, "Choose an extruder") }
                out.append(.hole(part: part, axis: axis, at: [across, up], sizeMm: width, shape: shape, depthMm: depth, endMm: end,
                                 minusSide: minus, wallExtruder: wall))
            default:
                throw Refusal(message: "Change \(n): choose whether to stretch a part or cut a hole.")
            }
        }
        return out
    }

    // MARK: an edit: the answer

    struct StepLine: Equatable, Identifiable { var id: Int; var text: String; var warnings: [String] }

    struct EditDone: Equatable {
        var title: String
        var text: String
        /// The hub's own sentence about what it did.
        var hubSummary: String?
        var saved: Choice
        var lines: [StepLine]
        /// Read back by the hub from the FILE IT SAVED, drawn like any inspection.
        var result: InspectView
    }

    private static func partName(_ r: ModelReport, _ index: Int?) -> String {
        if let index, let n = r.parts.compactMap(\.value).first(where: { $0.index == index })?.name, !n.isEmpty { return n }
        if let index { return "part \(index)" }
        return "a part"
    }

    static func stepLine(_ lossy: ModelLossy<ModelStepReport>, position: Int, report r: ModelReport) -> StepLine {
        guard let s = lossy.value else {
            return StepLine(id: position, text: "The hub made a change, but its account of it could not be read.", warnings: [])
        }
        let who = partName(r, s.part)
        var t: String
        switch s.op {
        case "scale":
            t = "Stretched \(who) along \(s.axis)"
            if let f = s.factor, f.isFinite {
                if s.zonePlateMm.count == 2 {
                    t += ": the band from \(mm(s.zonePlateMm[0])) to \(mm(s.zonePlateMm[1])) mm was made \(String(format: "%.2f", f)) times longer."
                } else {
                    t += " by a factor of \(String(format: "%.2f", f))."
                }
            } else {
                t += "."
            }
            if !s.moved.isEmpty {
                let shifts = s.moved.compactMap(\.shiftPlateMm)
                let same = shifts.count == s.moved.count && zip(shifts, shifts.dropFirst()).allSatisfy { abs($0 - $1) < 0.01 }
                let n = plural(s.moved.count, "part", "parts")
                t += same ? " \(n) attached to it moved \(mm(shifts[0])) mm along \(s.axis) to stay on."
                          : " \(n) attached to it moved with it."
            }
        case "hole":
            let round = s.shape == "round"
            t = "Cut a \(round ? "round" : "hexagonal") hole into \(who)"
            if let w = s.sizeMm, w.isFinite { t += ", \(mm(w)) mm \(round ? "across" : "across the flats")" }
            if let a = s.entryPlateMm, let b = s.endPlateMm, a.isFinite, b.isFinite { t += ", from \(mm(a)) to \(mm(b)) mm along \(s.axis)" }
            if let d = s.depthPlateMm, d.isFinite { t += " (\(mm(d)) mm deep)" }
            t += "."
            if let v = s.volumeRemovedPlateMm3, v.isFinite { t += " It took out \(volumeText(v))." }
        case "rotate":
            let d = s.degrees.map { String(format: "%g", $0) } ?? "?"
            t = "Turned the whole model \(d)° about \(s.axis), then set it back down on the bed."
        case "mirror":
            t = "Mirrored the whole model across \(s.axis) (\(mirrorWords(s.axis))), then set it back down on the bed."
        case "lay_flat":
            if let h = s.faceHeightPlateMm, h.isFinite, h > 0.05 {
                t = "Turned the face you tapped to face down. Another part of the model is lower, so that face sits \(mm(h)) mm above the bed."
            } else {
                t = "Laid the face you tapped flat on the bed."
            }
        case "emboss":
            let what = s.text.map { "“\($0)”" } ?? "lettering"
            let engraved = s.mode == "engraved"
            t = engraved ? "Engraved \(what) into \(who) where you tapped" : "Raised \(what) on \(who) where you tapped"
            if let h = s.sizeMm, h.isFinite { t += ", \(mm(h)) mm tall" }
            t += "."
            if let v = s.volumeChangePlateMm3, v.isFinite, abs(v) > 0 {
                t += engraved ? " It took out \(volumeText(abs(v)))." : " It added \(volumeText(abs(v)))."
            }
        case "split":
            let n = s.pieces ?? s.objects.count
            t = n > 0 ? "Split it into \(plural(n, "piece", "pieces")), each its own object in one new 3MF, so the slicer can arrange and colour them separately."
                      : "Split it into its separate pieces, each its own object in one new 3MF."
        default:
            t = "The hub made a “\(s.op)” change and did not say more."
        }
        return StepLine(id: position, text: t, warnings: s.warnings)
    }

    /// The hub's answer to a saved edit, drawn. Everything the screen says about the result comes from `report`, which the hub
    /// read back from the file it saved. An answer the app cannot read never says the edit failed: it may well have saved.
    static func mirrorWords(_ axis: String) -> String {
        switch axis { case "x": return "left becomes right"; case "y": return "front becomes back"; default: return "top becomes bottom" }
    }

    static func editDone(_ r: ModelEditResult, originalName: String) -> Result<EditDone, Refusal> {
        func cannot(_ why: String) -> Refusal {
            Refusal(message: "The hub's answer to the change could not be read (\(why)). If it saved the change, the new model is in your Library.")
        }
        guard let report = r.report else { return .failure(cannot("it sent no report")) }
        guard let item = r.model else { return .failure(cannot("it did not name the new model")) }
        if item.id.isEmpty { return .failure(cannot("the new model has no id")) }
        let name = item.name.isEmpty ? report.file : item.name
        var result = inspectView(report, modelName: name)
        for n in r.notes where !result.notes.contains(n) { result.notes.append(n) }
        for w in r.warnings where !result.warnings.contains(w) { result.warnings.append(w) }
        let format = item.path.flatMap(formatOf(path:)) ?? "3MF"
        // path and kind carry the new model's picture; without them it has none until the Library is reloaded.
        let saved = Choice(id: item.id, name: name, format: format, detail: item.detail ?? "", problem: nil,
                           path: item.path, kind: format.lowercased())
        let lines = r.steps.enumerated().map { stepLine($1, position: $0, report: report) }
        return .success(EditDone(title: "Saved as a new model",
                                 text: "Saved as “\(name)” in your Library. Your original, “\(originalName)”, is untouched.",
                                 hubSummary: r.summary, saved: saved, lines: lines, result: result))
    }
}

/// What the Model work screen holds and does. Talks to the hub through `HubAPI` only.
@MainActor
final class ModelWorkModel: ObservableObject {
    enum LibraryPhase: Equatable { case idle, loading, ready, failed(String) }

    @Published private(set) var libraryPhase: LibraryPhase = .idle
    @Published private(set) var library = ModelWork.LibraryView(countText: "", models: [], othersNote: nil, emptyTitle: nil, emptyMessage: nil)
    @Published private(set) var chosen: ModelWork.Choice?
    @Published private(set) var looking = false
    @Published private(set) var view: ModelWork.InspectView?
    @Published private(set) var viewError: String?
    @Published var drafts: [ModelWork.Draft] = []
    @Published var newName = ""
    @Published private(set) var making = false
    @Published private(set) var editError: String?
    @Published private(set) var done: ModelWork.EditDone?
    // Cut into / add onto (MeshCombine.swift).
    @Published var meshOpen = false
    @Published var meshDraft = MeshCombine.Draft()
    @Published var meshName = ""
    @Published private(set) var combining = false
    @Published private(set) var meshError: String?
    @Published private(set) var meshDone: MeshCombine.Done?

    // Direct manipulation (plan E4/E5, ModelWorkCanvas.swift): what a tap on the model does, and what it last found.
    @Published var tapMode: ModelPick.Mode = .look
    @Published private(set) var lastHit: ModelPick.Hit?
    /// A sentence about the last tap: what it filled in, or why it could not.
    @Published private(set) var tapNote: String?
    @Published private(set) var measureA: ModelPick.Hit?
    @Published private(set) var measureB: ModelPick.Hit?
    @Published var measureSnap = false
    /// Lettering where the model was tapped: what it says and how, as typed. Read when "Put it on" is tapped.
    @Published var emboss = ModelPick.EmbossDraft()
    @Published private(set) var embossError: String?
    @Published private(set) var measuring = false
    @Published private(set) var measurement: ModelMeasurement?
    @Published private(set) var measureError: String?
    /// Turning, mirroring, laying flat or splitting: the job running, and the hub's words if it refused.
    @Published private(set) var transforming = false
    @Published private(set) var transformError: String?
    /// "Make printable" on a STEP file: which one is being turned, and the answer.
    @Published private(set) var importingStep: String?
    @Published private(set) var stepError: String?
    /// The model's extent as the 3D view drew it (plate mm), for "from the middle" placements.
    var drawnBounds: ModelPreview3MF.Bounds?

    private let hubProvider: () -> HubAPI?
    /// Bumped on every tap that starts a hub job, so a slow answer for a model the customer has left is dropped.
    private var ask = 0

    init(hub: @escaping () -> HubAPI?, preselected: ModelWork.Choice? = nil) {
        hubProvider = hub
        chosen = preselected
    }

    var busy: Bool { looking || making || combining || transforming || importingStep != nil }

    /// The Library is read when the screen opens, and again after a change is saved. Never on a timer.
    func loadLibrary() async {
        guard let hub = hubProvider() else { libraryPhase = .failed("Connect your Mac to see your Library."); return }
        if libraryPhase != .ready { libraryPhase = .loading }
        do {
            library = ModelWork.libraryView(try await hub.library())
            libraryPhase = .ready
        } catch HubError.notFound {
            libraryPhase = .failed("This hub has no Library to look in. Update PrinterPilot on your Mac.")
        } catch {
            if HubError.isCancellation(error) { return }
            libraryPhase = .failed(HubStore.describe(error))
        }
    }

    /// A model is picked. Nothing is asked of the hub yet: "Look inside" is the click that asks.
    func choose(_ c: ModelWork.Choice) {
        guard !busy, c.problem == nil else { return }
        ask += 1
        chosen = c; view = nil; viewError = nil; editError = nil; done = nil; drafts = []; newName = ""
        resetMesh()
        resetPicks()
    }

    private func resetPicks() {
        lastHit = nil; tapNote = nil; measureA = nil; measureB = nil; measurement = nil; measureError = nil; transformError = nil
        embossError = nil
        drawnBounds = nil
    }

    // MARK: A tap on the model

    /// What a tap at `hit` (plate mm, from the 3D view) does in the current mode. Nothing here saves anything: a hole or a cut is
    /// only FILLED IN, ready for "Make the change" / "Make it"; a measurement is a read; laying flat waits for its own button.
    func tapped(_ hit: ModelPick.Hit) {
        guard !busy else { return }
        lastHit = hit
        switch tapMode {
        case .look:
            tapNote = ModelPick.whereWords(hit)
        case .hole:
            guard view?.edit != nil, !drafts.isEmpty else {
                tapNote = view == nil ? ModelPick.lookInsideFirst : (view?.cannotEdit ?? ModelWork.noPartToChange)
                return
            }
            let h = ModelPick.hole(at: hit)
            var d = drafts[drafts.count - 1]
            d.op = "hole"; d.axis = h.axis; d.across = h.across; d.up = h.up; d.direction = h.direction
            drafts[drafts.count - 1] = d
            tapNote = ModelPick.holeWords(h)
        case .place:
            let at = ModelPick.fromMiddle(hit, bounds: drawnBounds)
            meshDraft.atX = at[0]; meshDraft.atY = at[1]; meshDraft.atZ = at[2]
            meshDraft.restOnTop = false
            meshOpen = true
            tapNote = ModelPick.placeWords(at)
        case .layFlat:
            tapNote = ModelPick.layFlatReady
        case .emboss:
            embossError = nil
            tapNote = ModelPick.embossWords(hit)
        case .measure:
            if measureA == nil || measureB != nil {
                measureA = hit; measureB = nil; measurement = nil; measureError = nil
                tapNote = ModelPick.measureFirst
            } else {
                measureB = hit
                tapNote = nil
                Task { await measure() }
            }
        }
    }

    /// The distance between the two tapped points, from the hub. Reads only.
    func measure() async {
        guard let c = chosen, let a = measureA, let b = measureB, !measuring else { return }
        guard let hub = hubProvider() else { measureError = "Connect your Mac first."; return }
        measuring = true; measureError = nil
        defer { measuring = false }
        do {
            measurement = try await hub.modelMeasure(ModelMeasureRequest(modelId: c.id, a: ModelPick.rounded(a.point),
                                                                         b: ModelPick.rounded(b.point), snap: measureSnap))
        } catch {
            guard !HubError.isCancellation(error) else { return }
            if case HubError.notFound = error { measureError = "This hub is too old to measure a model. Update PrinterPilot on your Mac." }
            else { measureError = HubStore.describe(error) }
        }
    }

    /// Ask again with snapping switched, for the same two points.
    func remeasure() { if measureA != nil, measureB != nil { Task { await measure() } } }

    // MARK: Whole-model verbs

    /// Turn, mirror, lay flat or split. Saves a NEW Library model (the original is untouched) and puts it on screen.
    func transform(_ steps: [ModelStep]) async {
        guard let c = chosen, !busy, !steps.isEmpty else { return }
        guard let hub = hubProvider() else { transformError = "Connect your Mac first. The change is made there."; return }
        ask += 1
        let mine = ask
        transforming = true; transformError = nil; editError = nil; meshDone = nil
        defer { if ask == mine { transforming = false } }
        do {
            let r = try await hub.modelEdit(ModelEditRequest(modelId: c.id, name: newName, steps: steps))
            guard ask == mine else { return }
            switch ModelWork.editDone(r, originalName: c.name) {
            case .failure(let f): transformError = f.message
            case .success(let d):
                done = d
                view = d.result
                chosen = d.saved
                drafts = d.result.edit?.parts.first.map { [.blank(firstPart: $0.value)] } ?? []
                newName = ""
                resetPicks()
                Task { await loadLibrary() }
            }
        } catch {
            guard ask == mine, !HubError.isCancellation(error) else { return }
            transformError = Self.editWords(error)
        }
    }

    /// "Put it on": the lettering typed, where the model was last tapped. What was typed is read HERE; a bad number is a sentence
    /// and nothing is sent. Saved as a NEW Library model, like every other change.
    func putLettering() async {
        guard let h = lastHit, !busy else { return }
        embossError = nil
        let step: ModelStep
        do { step = try ModelPick.embossStep(h, emboss) } catch let r as ModelWork.Refusal { embossError = r.message; return } catch { return }
        await transform([step])
    }

    /// "Lay this face flat", for the last tap.
    func layFlat() async {
        guard let h = lastHit else { return }
        await transform([ModelPick.layFlatStep(h)])
    }

    // MARK: STEP files

    /// "Make printable": the hub turns a STEP file into an STL saved as a NEW Library model, which is then chosen and shown.
    func makePrintable(_ step: ModelWork.Choice) async {
        guard !busy else { return }
        guard let hub = hubProvider() else { stepError = "Connect your Mac first. This is done there."; return }
        ask += 1
        let mine = ask
        importingStep = step.id; stepError = nil
        defer { if ask == mine { importingStep = nil } }
        do {
            let r = try await hub.modelFromStep(modelId: step.id, name: nil)
            guard ask == mine else { return }
            switch MeshCombine.done(r, originalName: step.name) {
            case .failure(let f): stepError = f.message
            case .success(let d):
                await loadLibrary()
                importingStep = nil
                choose(d.saved)
                meshDone = d
            }
        } catch {
            guard ask == mine, !HubError.isCancellation(error) else { return }
            if case HubError.notFound = error { stepError = "This hub is too old to open a STEP file. Update PrinterPilot on your Mac." }
            else { stepError = HubStore.describe(error) }
        }
    }

    private func resetMesh() {
        meshOpen = false; meshDraft = MeshCombine.Draft(); meshName = ""; meshError = nil; meshDone = nil
    }

    func lookInside() async {
        guard let c = chosen, !busy else { return }
        guard let hub = hubProvider() else { viewError = "Connect your Mac first. Looking inside a model happens there."; return }
        ask += 1
        let mine = ask
        view = nil; viewError = nil; editError = nil; done = nil; drafts = []; meshDone = nil
        looking = true
        defer { if ask == mine { looking = false } }
        do {
            let i = try await hub.modelInspect(modelId: c.id)
            guard ask == mine else { return }
            let v = ModelWork.inspectView(i.report, modelName: c.name)
            view = v
            if let form = v.edit, let first = form.parts.first { drafts = [.blank(firstPart: first.value)] }
        } catch {
            guard ask == mine, !HubError.isCancellation(error) else { return }
            viewError = Self.inspectWords(error)
        }
    }

    static func inspectWords(_ e: Error) -> String {
        switch e {
        case HubError.notFound: return ModelWork.tooOld
        case HubError.decoding: return "The hub's report on this model could not be read."
        default: return HubStore.describe(e)
        }
    }

    func addStep() {
        guard !making, let first = view?.edit?.parts.first, drafts.count < ModelWork.maxSteps else { return }
        drafts.append(.blank(firstPart: first.value))
    }

    func removeStep(_ id: UUID) { if !making { drafts.removeAll { $0.id == id } } }

    /// "Make the change". The typed text is read HERE; a bad number is a sentence and nothing is sent.
    func make() async {
        guard let c = chosen, !busy, view?.edit != nil else { return }
        editError = nil; meshDone = nil
        let steps: [ModelStep]
        do { steps = try ModelWork.buildSteps(drafts) } catch let r as ModelWork.Refusal { editError = r.message; return } catch { return }
        guard let hub = hubProvider() else { editError = "Connect your Mac first. The change is made there."; return }
        ask += 1
        let mine = ask
        making = true
        defer { if ask == mine { making = false } }
        do {
            let r = try await hub.modelEdit(ModelEditRequest(modelId: c.id, name: newName, steps: steps))
            guard ask == mine else { return }
            switch ModelWork.editDone(r, originalName: c.name) {
            case .failure(let f): editError = f.message
            case .success(let d):
                done = d
                view = d.result
                // What is on screen is now the NEW model, so a further change must apply to it, not to the one it came from.
                chosen = d.saved
                drafts = d.result.edit?.parts.first.map { [.blank(firstPart: $0.value)] } ?? []
                newName = ""
                Task { await loadLibrary() }
            }
        } catch {
            guard ask == mine, !HubError.isCancellation(error) else { return }
            editError = Self.editWords(error)
        }
    }

    /// Other Library models, for "cut with / add another model": every usable model except the one being changed. A model on its
    /// own is a fine tool, but cutting a model with itself is never what was meant.
    var toolChoices: [ModelWork.Choice] { library.models.filter { $0.problem == nil && $0.id != chosen?.id } }

    func toggleMesh() {
        guard !busy else { return }
        meshOpen.toggle()
    }

    /// The tool is switched to "another model": the Library list is read (a list, not a job) if it has not been yet.
    func chooseToolKind(_ kind: String) {
        meshDraft.toolKind = kind
        if kind == "model", libraryPhase == .idle { Task { await loadLibrary() } }
    }

    /// "Make it". The typed text is read HERE; a bad number is a sentence and nothing is sent. Runs only on this tap.
    func combine() async {
        guard let c = chosen, !busy else { return }
        meshError = nil
        let req: MeshCombineRequest
        do { req = try MeshCombine.request(baseId: c.id, draft: meshDraft, name: meshName) }
        catch let r as ModelWork.Refusal { meshError = r.message; return } catch { return }
        guard let hub = hubProvider() else { meshError = "Connect your Mac first. This is done there."; return }
        ask += 1
        let mine = ask
        combining = true
        defer { if ask == mine { combining = false } }
        do {
            let r = try await hub.meshCombine(req)
            guard ask == mine else { return }
            switch MeshCombine.done(r, originalName: c.name) {
            case .failure(let f): meshError = f.message
            case .success(let d):
                meshDone = d
                // What is on screen is now the NEW model: a further change applies to it, and what was read of the old one is stale.
                chosen = d.saved
                view = nil; viewError = nil; done = nil; drafts = []; newName = ""
                meshDraft = MeshCombine.Draft(); meshName = ""; meshOpen = false
                Task { await loadLibrary() }
            }
        } catch {
            guard ask == mine, !HubError.isCancellation(error) else { return }
            meshError = Self.meshWords(error)
        }
    }

    static func meshWords(_ e: Error) -> String {
        switch e {
        case HubError.notFound: return MeshCombine.tooOld
        case HubError.transport(let m) where m.lowercased().contains("timed out"): return MeshCombine.noAnswer
        default: return HubStore.describe(e)
        }
    }

    static func editWords(_ e: Error) -> String {
        switch e {
        case HubError.notFound: return ModelWork.tooOld
        case HubError.transport(let m) where m.lowercased().contains("timed out"): return ModelWork.editNoAnswer
        default: return HubStore.describe(e)
        }
    }
}

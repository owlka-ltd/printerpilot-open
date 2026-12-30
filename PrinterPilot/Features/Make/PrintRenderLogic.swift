import Foundation

/// WHAT TAPPING A PRINT'S RENDER OPENS, decided in one pure place.
///
/// Tapping the SV08's running print showed "No model to open ... there is no model with that name in your Library" with two buttons,
/// one of them "Not now". That is the app saying no. THE RULE: a tap on a print's picture ALWAYS opens something useful in Make, and
/// no case here is an alert. What differs is only what Make shows:
///
///  * `.model`: the hub linked the model this print was made from (or the Library has one of that name): the model;
///  * `.keptGcode`: the hub kept the G-code but knows no model: the G-code itself (layers, the settings it was sliced with,
///    Add to the queue) with ONE quiet line, "Original model not found yet", and a "Find the original" button;
///  * `.fetching`: the hub is still getting the G-code: the same screen in a fetching state, with the hub's own sentence;
///  * `.nothingKept`: the hub holds nothing for this print: still a screen, saying so in words and offering the search.
enum PrintRenderTarget: Equatable {
    case model(path: String, name: String, scale: Double?, keptGcodePath: String?)
    case keptGcode(path: String, name: String)
    case fetching(sentence: String, progress: Double?)
    case nothingKept(sentence: String)

    static let originalNotFoundLine = "Original model not found yet"
    static let findOriginalButton = "Find the original"
    static let fetchingFallback = "Getting the G-code from the printer so the hub can keep it."

    /// `files` is nil from an older hub or when asking failed; `library` is nil when the Library could not be read.
    /// Order is fixed: the hub's link, then a Library model of the same name, then the kept G-code, then a fetch in progress.
    static func decide(files: PrintFiles?, file: String, library: [LibraryItem]?) -> PrintRenderTarget {
        let kept = files?.gcode.flatMap { $0.isKept ? $0.path : nil }
        if let s = files?.source, !s.path.isEmpty {
            let name = [s.file, s.name].compactMap { $0 }.first { !$0.isEmpty } ?? (s.path as NSString).lastPathComponent
            return .model(path: s.path, name: name, scale: validScale(s.scale), keptGcodePath: kept)
        }
        if let library, let m = LibraryMatch.find(file: file, in: library), let path = m.path {
            return .model(path: path, name: m.name, scale: nil, keptGcodePath: kept)
        }
        if let kept { return .keptGcode(path: kept, name: files?.gcode?.name ?? file) }
        if let g = files?.gcode, g.isComing {
            var said = g.sentence?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if said.isEmpty || PrintFilesCardContent.missingWording.contains(where: { said.lowercased().contains($0) }) {
                said = fetchingFallback
            }
            var p: Double?
            if let d = g.done, let t = g.total, t > 0 { p = min(max(d / t, 0), 1) }
            return .fetching(sentence: said, progress: p)
        }
        let name = PrintName.of(file: file).title
        let hub = files?.gcode?.sentence?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let said = hub.isEmpty ? "The hub has not kept a copy of the file for \(name)." : hub
        return .nothingKept(sentence: said + " You can still look for the original model on this Mac and on MakerWorld and Printables.")
    }

    /// The scale the hub sent, only when it is a usable fraction.
    static func validScale(_ s: Double?) -> Double? {
        guard let s, s.isFinite, s > 0 else { return nil }
        return s
    }

    /// Whether the screen shows the "Original model not found yet" line and button: there is no model behind the print.
    var offersFindOriginal: Bool {
        if case .model = self { return false }
        return true
    }

    /// The G-code the screen can show layers, settings and Add to queue for, when the hub holds it.
    var keptGcode: (path: String, name: String)? {
        switch self {
        case .keptGcode(let p, let n): return (p, n)
        case .model(_, let n, _, let g?): return (g, n)
        default: return nil
        }
    }

    /// WHAT A TAP ON THE SHEET'S PICTURE OPENS. The model in 3D when there is one; else the kept G-code in 3D (the layers view rotates and
    /// zooms); only with neither, the flat picture.
    enum Tap: Equatable {
        case model3D
        case gcode3D
        case flatPicture
    }

    var tap: Tap {
        switch self {
        case .model: return .model3D
        case .keptGcode: return .gcode3D
        default: return keptGcode != nil ? .gcode3D : .flatPicture
        }
    }

    /// The hub is still working: the screen keeps asking.
    var isFetching: Bool { if case .fetching = self { return true } else { return false } }
}

/// "Printed at 60%": said plainly beside a model the print was a different size from.
enum PrintedAt {
    static func words(_ scale: Double?) -> String? {
        guard let s = PrintRenderTarget.validScale(scale) else { return nil }
        return "Printed at \(Int((s * 100).rounded()))%"
    }
}

/// What the print render screen is about; what the card hands over when tapped.
struct PrintRenderRequest: Identifiable, Equatable {
    let printerId: String
    let file: String
    var id: String { "\(printerId)|\(file)" }
    /// The plate hint for the 3D viewer. Every way of opening 3D from this print carries it.
    var plateRef: PlateRef? { ModelAccess.plateRef(file: file, printerId: printerId) }
}

/// What "Find the original" says when it is done, in words, so "nothing found" is never a bare empty list.
enum FindOriginalWords {
    static let spinner = "Looking on this Mac and on MakerWorld and Printables…"

    /// Said when there are no candidates at all: where was looked.
    static func nothingFound(_ r: FindOriginalResult) -> String {
        let places = r.searched.filter { !$0.isEmpty }
        let list: String
        switch places.count {
        case 0: list = "this Mac, MakerWorld and Printables"
        case 1: list = places[0]
        default: list = places.dropLast().joined(separator: ", ") + " and " + places[places.count - 1]
        }
        return "Nothing that looks like this print turned up. PrinterPilot looked in \(list)."
    }

    static func hasAnything(_ r: FindOriginalResult) -> Bool { !r.local.isEmpty || !r.online.isEmpty }

    /// The candidate's own scale as the line under its name, or nil.
    static func scaleLine(_ c: FindOriginalResult.LocalCandidate) -> String? { PrintedAt.words(c.scale) }
}


/// THE PICTURE ON THE "This print" SHEET: the model's render when a model is linked, else the print's own picture. Decided
/// once the hub has answered and then kept (`PrintRenderModel.picture`), because a picture must not change source between refreshes.
enum PrintRenderPicture {
    static func choose(target: PrintRenderTarget, request: PrintRenderRequest) -> PictureRequest {
        if case .model(let path, _, _, _) = target {
            return .file(path: path, kind: JobsLogic.kind(ofFile: path), large: true)
        }
        return .currentJob(printerId: request.printerId, file: request.file, large: true)
    }
}

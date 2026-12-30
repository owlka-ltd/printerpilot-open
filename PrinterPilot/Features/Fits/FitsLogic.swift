import Foundation
import CoreGraphics

// HOW MANY FIT: the decisions that need no screen.

enum FitsLogic {
    /// A plate longer than a day, or heavier than one 1 kg reel less a margin, is the hub's definition of "long" (its LONG_PLATE_S
    /// and ONE_REEL_G). The phone applies the same limits to a SLICED copies plate, where the real numbers are known.
    static let longSeconds: Double = 24 * 3600
    static let reelGrams: Double = 960

    // MARK: what to show

    /// Can this source be asked? Only a model file the hub holds, or a prepared job. A file that exists only on the phone has no
    /// path the hub can read.
    static func supports(_ source: ModelSource) -> Bool {
        switch source {
        case .adaptJob: return true
        case .hubPath(let p, _): return CopiesLogic.isModel(p)
        case .localFile: return false
        }
    }

    /// The line is shown only when at least one printer has a plate the hub knows. Nothing at all otherwise.
    static func shows(_ answer: FitsAnswer?) -> Bool {
        guard let answer else { return false }
        return answer.printers.contains { $0.bed != nil }
    }

    /// "Prepare N" is offered only for a model the Library holds. A site model page counts without adding, so the licence question
    /// (asked by "Print this") is never skipped; and a plate that fits nothing has nothing to prepare.
    static func offersPrepare(allowsPrepare: Bool, printer: FitsPrinter) -> Bool { allowsPrepare && range(printer) != nil }

    /// The muted line in the sheet when `Prepare N` is not offered.
    static let useThisToPrepare = "To get copies ready, use Print this on the model page."

    /// The printers worth a section: all of them, in the hub's order (the headline is in that order too).
    static func sections(_ answer: FitsAnswer) -> [FitsPrinter] { answer.printers }

    // MARK: the count control

    /// The number to start from and the range of the stepper. 1...fits, defaulting to a full plate.
    static func range(_ p: FitsPrinter) -> ClosedRange<Int>? { p.fits >= 1 ? 1...p.fits : nil }
    static func clamp(_ n: Int, _ p: FitsPrinter) -> Int { min(max(n, 1), max(p.fits, 1)) }

    static func prepareTitle(count: Int, printer: FitsPrinter) -> String { "Prepare \(count) for the \(printer.name)" }

    // MARK: the estimate line

    static func hours(_ seconds: Double) -> String {
        let h = seconds / 3600
        if h >= 1 { return "\(Int(h.rounded())) h" }
        return "\(max(1, Int((seconds / 60).rounded()))) min"
    }

    /// "About 52 h · 730 g. From your 9-copy print of this model on the Snapmaker U1." The hub's figure is for a FULL plate;
    /// for a smaller count it is scaled per copy. nil when the hub gave no estimate.
    static func estimateLine(_ p: FitsPrinter, count: Int, allowsPrepare: Bool = true) -> String? {
        guard let e = p.estimate, p.fits >= 1, e.grams != nil || e.seconds != nil else { return nil }
        let k = Double(count) / Double(p.fits)
        var parts: [String] = []
        if let s = e.seconds { parts.append(hours(s * k)) }
        if let g = e.grams { parts.append("\(Int((g * k).rounded())) g") }
        var line = "About " + parts.joined(separator: " \u{00B7} ")
        if let b = e.basis, !b.isEmpty { line += ". " + wording(b, allowsPrepare: allowsPrepare) } else { line += "." }
        return line
    }

    /// WHERE "Prepare" IS SAID. A model that is not in the Library (a site page) has no Prepare button, so "comes with Prepare" would
    /// point at something that is not on the screen. The hub's sentence is kept; only that phrase changes.
    static let preparePhrase = "comes with Prepare"
    static func pointsAtPrepare(_ text: String) -> Bool { text.contains("with Prepare") }
    static let siteNote = "The time and weight are worked out when you add it to your library and prepare a plate."
    static func wording(_ text: String, allowsPrepare: Bool) -> String {
        allowsPrepare ? text : text.replacingOccurrences(of: preparePhrase, with: "comes when you prepare a plate in your library")
    }

    /// What to say under a printer that has no estimate: the hub's own note, if it gave one.
    static func noEstimateLine(_ p: FitsPrinter, answer: FitsAnswer, allowsPrepare: Bool = true) -> String? {
        guard p.estimate == nil, p.fits >= 1, let note = answer.estimateNote else { return nil }
        return allowsPrepare ? note : siteNote
    }

    // MARK: a sliced plate that is too much

    struct LongPlate: Equatable {
        var sentence: String
        var suggested: Int
        var buttonTitle: String { "Use \(suggested) \(suggested == 1 ? "copy" : "copies")" }
    }

    /// After a slice of a plate of `copies` copies: is it over a day or a reel, and if so how many copies stay under both?
    /// `copies` unknown or 1: nothing (there is nothing to take off). Time and weight unknown: nothing. One of them unknown: the
    /// other alone decides. M = the largest count with M x per-copy time <= 24 h and M x per-copy weight <= 960 g, at least 1.
    static func longPlate(copies: Int?, seconds: Int?, grams: Double?) -> LongPlate? {
        guard let n = copies, n > 1 else { return nil }
        let secs = seconds.flatMap { $0 > 0 ? Double($0) : nil }
        let g = grams.flatMap { $0 > 0 ? $0 : nil }
        guard secs != nil || g != nil else { return nil }
        let over = (secs.map { $0 > longSeconds } ?? false) || (g.map { $0 > reelGrams } ?? false)
        guard over else { return nil }
        var m = n
        // Largest M that keeps both under. Counted down, so it follows the same arithmetic as the hub's `suggest`.
        while m > 1 {
            let t = secs.map { $0 / Double(n) * Double(m) <= longSeconds } ?? true
            let w = g.map { $0 / Double(n) * Double(m) <= reelGrams } ?? true
            if t && w { break }
            m -= 1
        }
        var bits: [String] = []
        if let secs { bits.append(hours(secs)) }
        if let g { bits.append("\(Int(g.rounded())) g") }
        return LongPlate(sentence: "This plate is about \(bits.joined(separator: " / ")).", suggested: m)
    }
}

// MARK: - The drawing

/// Plate millimetres to points. The y axis is UP on the plate (the front of the bed is the small y), so it is flipped to screen.
struct PlateGeometry: Equatable {
    let minX: Double, minY: Double, width: Double, height: Double

    init?(bed: FitsBed) {
        let xs = bed.polygon.compactMap { $0.count >= 2 ? $0[0] : nil }
        let ys = bed.polygon.compactMap { $0.count >= 2 ? $0[1] : nil }
        guard let x0 = xs.min(), let x1 = xs.max(), let y0 = ys.min(), let y1 = ys.max(), x1 > x0, y1 > y0 else { return nil }
        minX = x0; minY = y0; width = x1 - x0; height = y1 - y0
    }

    var aspect: CGFloat { CGFloat(width / height) }

    /// Points per millimetre when the plate is drawn `drawnWidth` wide.
    func scale(drawnWidth: CGFloat) -> CGFloat { drawnWidth / CGFloat(width) }

    func point(_ p: [Double], drawn size: CGSize) -> CGPoint {
        let s = scale(drawnWidth: size.width)
        return CGPoint(x: (p[0] - minX) * s, y: size.height - (p[1] - minY) * s)
    }

    /// One number per copy, 1...N in the order the hub listed them (front row first, left to right), at the copy's centre.
    static func labels(_ layout: [FitsPlacement]) -> [(number: Int, centre: [Double])] {
        layout.enumerated().map { i, c in
            let pts = c.polygon.filter { $0.count >= 2 }
            let cx = pts.isEmpty ? c.x : pts.map { $0[0] }.reduce(0, +) / Double(pts.count)
            let cy = pts.isEmpty ? c.y : pts.map { $0[1] }.reduce(0, +) / Double(pts.count)
            return (i + 1, [cx, cy])
        }
    }
}

// MARK: - Where a copies plate came from

/// A plate this app asked the hub to make, remembered so that after a SLICE of it the "Use M copies" offer knows how many copies
/// it holds and which file to ask again from (asking again from the plate would multiply the multiples).
@MainActor
enum CopiesPlates {
    struct Entry: Equatable { var original: String; var count: Int; var printerId: String? }
    private(set) static var known: [String: Entry] = [:]
    static func record(plate: String, original: String, count: Int, printerId: String?) {
        known[plate] = Entry(original: original, count: count, printerId: printerId)
    }
    static func entry(for plate: String) -> Entry? { known[plate] }
    static func forgetAll() { known = [:] }
}
